"""Exercise Windows scanner installation and fail-closed artifact scanning."""
# cspell: ignore msys

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[1] / "upload-artifact" / "scripts"
BASH = shutil.which("bash")

MOCK_COMMAND = r"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

name = Path(sys.argv[0]).name
args = sys.argv[1:]
failure = os.environ.get("MOCK_FAILURE", "")
with Path(os.environ["MOCK_CALLS"]).open("a", encoding="utf-8") as log:
    log.write(json.dumps([name, *args]) + "\n")
if name == "uname":
    print("x86_64" if args else "MINGW64_NT-10.0")
elif name == "gh":
    print("v8.30.1")
elif name == "curl":
    if failure == "download":
        sys.exit(22)
    Path(args[args.index("-o") + 1]).write_bytes(b"mock archive")
elif name == "cygpath":
    print(args[1])
elif name == "pwsh":
    assert Path(os.environ["GITLEAKS_ARCHIVE"]).read_bytes() == b"mock archive"
    if failure == "extract":
        sys.exit(1)
    target = Path(os.environ["GITLEAKS_BINARY"])
    target.write_text(
        '#!/bin/bash\n'
        'if [[ "$1" == "--version" ]]; then\n'
        '  [[ "${MOCK_FAILURE:-}" != "binary" ]] || exit 126\n'
        '  [[ "${MOCK_FAILURE:-}" != "empty-version" ]] || exit 0\n'
        '  echo 8.30.1\n'
        'else\n'
        '  printf "%s\\n" "$@" > "$MOCK_SCAN_ARGS"\n'
        '  exit "${MOCK_SCAN_EXIT:-0}"\n'
        'fi\n',
        encoding="utf-8",
    )
    target.chmod(0o755)
else:
    raise AssertionError(f"Unexpected command: {name}")
"""


def _environment(tmp_path: Path, failure: str = "") -> dict[str, str]:
    """Create an isolated Git Bash simulation with no unzip or real downloads.

    Args:
        tmp_path: Directory for the fake runner and scanner.
        failure: Installation stage that should fail.

    Returns:
        Environment for running the real installer and scanning scripts.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    home = tmp_path / "Runner's home directory"
    home.mkdir()
    for name in ("tr", "find", "head", "mkdir", "mktemp", "rm"):
        command = shutil.which(name)
        assert command is not None
        (bin_dir / name).symlink_to(command)
    (bin_dir / "python3").symlink_to(sys.executable)
    for name in ("uname", "gh", "curl", "cygpath", "pwsh"):
        command_path = bin_dir / name
        command_path.write_text(MOCK_COMMAND, encoding="utf-8")
        command_path.chmod(0o755)
    return {
        **os.environ,
        "HOME": str(home),
        "PATH": str(bin_dir),
        "OSTYPE": "msys",
        "PROCESSOR_ARCHITECTURE": "AMD64",
        "TMPDIR": str(tmp_path),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_PATH": str(tmp_path / "github-path"),
        "MOCK_CALLS": str(tmp_path / "calls"),
        "MOCK_FAILURE": failure,
        "MOCK_SCAN_ARGS": str(tmp_path / "scan-args"),
    }


def _run(script: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Execute a production shell script with the isolated runner environment.

    Args:
        script: Script filename relative to the artifact action's scripts.
        env: Isolated runner environment.

    Returns:
        Script output and exit status.
    """
    assert BASH is not None
    return subprocess.run(
        [BASH, str(SCRIPTS / script)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


@pytest.mark.parametrize("ostype", ["msys", "cygwin"])
@pytest.mark.parametrize("scan_exit", [0, 1])
@pytest.mark.parametrize("publish_path", [True, False])
def test_windows_install_and_scan(
    tmp_path: Path, ostype: str, scan_exit: int, publish_path: bool
) -> None:
    """Install without unzip and preserve scanner failures and redaction.

    Args:
        tmp_path: Fake runner directory.
        ostype: Windows Bash platform to emulate.
        scan_exit: Expected scanner exit status.
        publish_path: Whether to provide GitHub's path output file.
    """
    env = _environment(tmp_path)
    env["OSTYPE"] = ostype
    if not publish_path:
        del env["GITHUB_PATH"]
    result = _run("ensure-gitleaks.sh", env)
    assert result.returncode == 0, result.stderr
    binary = Path(env["HOME"]) / ".local" / "bin" / "gitleaks.exe"
    assert binary.is_file()
    if publish_path:
        path_output = Path(env["GITHUB_PATH"]).read_text(encoding="utf-8")
        assert path_output.strip() == str(binary.parent)
    output = Path(env["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
    assert "platform=windows_x64" in output
    assert "version=8.30.1" in output
    calls = [
        json.loads(line)[0]
        for line in Path(env["MOCK_CALLS"]).read_text(encoding="utf-8").splitlines()
    ]
    assert "pwsh" in calls
    assert "unzip" not in calls
    artifact = tmp_path / "artifact.txt"
    artifact.write_text("scan this artifact", encoding="utf-8")
    env.update(INPUT_PATH=str(artifact), MOCK_SCAN_EXIT=str(scan_exit))
    result = _run("run-gitleaks.sh", env)
    assert result.returncode == scan_exit, result.stderr
    args = Path(env["MOCK_SCAN_ARGS"]).read_text(encoding="utf-8").splitlines()
    assert args == [
        "dir",
        "-v",
        "--redact=100",
        "--no-banner",
        "--max-archive-depth=2",
        str(artifact),
    ]


@pytest.mark.parametrize("failure", ["download", "extract", "binary", "empty-version"])
def test_windows_installation_failure(tmp_path: Path, failure: str) -> None:
    """Do not report success or publish a path when installation fails.

    Args:
        tmp_path: Fake runner directory.
        failure: Installation stage that should fail.
    """
    env = _environment(tmp_path, failure)
    result = _run("ensure-gitleaks.sh", env)
    assert result.returncode != 0
    assert not Path(env["GITHUB_OUTPUT"]).exists()
    assert not Path(env["GITHUB_PATH"]).exists()


def test_existing_scanner_path_with_spaces(tmp_path: Path) -> None:
    """Reuse a working scanner without attempting extraction or downloads.

    Args:
        tmp_path: Fake runner directory.
    """
    env = _environment(tmp_path)
    bin_dir = tmp_path / "existing scanner directory"
    bin_dir.mkdir()
    scanner = bin_dir / "gitleaks"
    scanner.write_text("#!/bin/bash\necho 8.30.1\n", encoding="utf-8")
    scanner.chmod(0o755)
    env["PATH"] = os.pathsep.join([str(bin_dir), env["PATH"]])
    result = _run("ensure-gitleaks.sh", env)
    assert result.returncode == 0, result.stderr
    artifact = tmp_path / "artifact.txt"
    artifact.write_text("scan this artifact", encoding="utf-8")
    env["INPUT_PATH"] = str(artifact)
    result = _run("run-gitleaks.sh", env)
    assert result.returncode == 0, result.stderr
    calls = Path(env["MOCK_CALLS"]).read_text(encoding="utf-8")
    assert '"curl"' not in calls
    assert '"pwsh"' not in calls

"""Tests that the breaking-change summary escapes spec-derived content.

The detector workflow builds a Markdown summary from oasdiff findings —
finding text and endpoint paths derived from the PR's own OpenAPI spec —
and the companion post workflow posts it verbatim with
``pull-requests: write`` under the bot identity. A crafted spec (enum
values, property names, paths) must not be able to inject live markup
into that comment.

These tests run the actual JavaScript from the workflow YAML under node
with a stubbed ``core`` client, following the pattern in
``tests/changelog/test_changelog_commenter.py``. The harness shape is a
deliberate mirror of that file; pylint's duplicate-code check fires on
the shared shape, so it is disabled for this module.
"""

# pylint: disable=duplicate-code

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

NODE = shutil.which("node")

TESTS_DIR = Path(__file__).parent
REPO_ROOT = TESTS_DIR.parent.parent
DETECTOR_WORKFLOW_PATH = (
    REPO_ROOT / ".github" / "workflows" / "oasdiff-detect-breaking-changes.yml"
)

_HARNESS = r"""
const calls = { outputs: {}, warnings: [] };
const core = {
  info: () => {},
  warning: (m) => { calls.warnings.push(m); },
  setOutput: (k, v) => { calls.outputs[k] = v; },
};
process.env.HAS_BREAKING = __HAS_BREAKING__;
process.env.SPEC_PATH = __SPEC_PATH__;
process.env.BASE_REF = 'main';
process.env.HEAD_REF = 'evil-branch';
process.env.OASDIFF_VERSION = '1.18.5';
process.env.OVERRIDE_LABEL = 'breaking-change-approved';

(async () => {
__SCRIPT__
})().then(() => {
  console.log('__CALLS__' + JSON.stringify(calls));
}).catch((e) => {
  console.error(e && e.stack ? e.stack : e);
  process.exit(1);
});
"""

EVIL_TEXT = "removed the `legacy_id` property [pwned](https://evil.example)"
EVIL_PATH = "/api/v1/jobs/{id}`[x](https://evil.example)"
EVIL_FINDINGS = [
    {
        "id": "response-property-removed",
        "level": 3,
        "text": EVIL_TEXT,
        "path": EVIL_PATH,
        "operation": "GET",
    }
]


def _extract_script() -> str:
    """Extract the summary-building script from the detector workflow.

    Returns:
        The github-script JavaScript for the "Build structured results"
        step, with /tmp/ paths rewritten to the harness directory.
    """
    workflow = yaml.safe_load(DETECTOR_WORKFLOW_PATH.read_text(encoding="utf-8"))  # type: ignore[no-untyped-call]
    steps = workflow["jobs"]["detect"]["steps"]
    script = str(
        next(
            step["with"]["script"]
            for step in steps
            if step.get("name") == "Build structured results"
        )
    )
    return script


def _visible_markdown(body: str) -> str:
    """Strip code constructs from a Markdown body.

    Approximates what GitHub renders outside code spans and fenced
    blocks, so tests can assert that spec-derived content cannot break
    out of its code construct and render live markup.

    Args:
        body: The summary text produced by the workflow script.

    Returns:
        The body with inline code spans removed.
    """
    stripped = re.sub(r"(`{2,})[\s\S]*?\1", "", body)
    stripped = re.sub(r"`[^`\n]*`", "", stripped)
    return stripped


def _run_build_results(tmp_path: Path, has_breaking: bool) -> dict[str, Any]:  # pylint: disable=inconsistent-return-statements
    """Run the summary-building script under node with a stubbed core.

    Args:
        tmp_path: Temporary directory for the raw findings fixture and
            the generated harness.
        has_breaking: Value for the HAS_BREAKING environment variable.

    Returns:
        Parsed record of outputs and warnings produced by the script.
    """
    assert NODE is not None, "node is required by these tests"

    (tmp_path / "breaking-raw.json").write_text(
        json.dumps(EVIL_FINDINGS), encoding="utf-8"
    )

    script = _extract_script().replace("'/tmp/", f"'{tmp_path}/")
    harness = (
        _HARNESS.replace("__HAS_BREAKING__", json.dumps(has_breaking))
        .replace("__SPEC_PATH__", json.dumps("openapi/spec.yaml"))
        .replace("__SCRIPT__", script)
    )
    harness_path = tmp_path / "harness.js"
    harness_path.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        [NODE, harness_path.name],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        pytest.fail(f"Summary script crashed under node:\n{proc.stderr}\n{proc.stdout}")
    for line in proc.stdout.splitlines():
        if line.startswith("__CALLS__"):
            return json.loads(line[len("__CALLS__") :])  # type: ignore[no-any-return]
    pytest.fail(f"No __CALLS__ marker in node output:\n{proc.stdout}")


pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


class TestSummaryEscaping:
    """Spec-derived finding text must render inertly in the summary."""

    def test_finding_text_cannot_inject_markup(self, tmp_path: Path) -> None:
        """Crafted oasdiff text and paths stay inside code constructs.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        calls = _run_build_results(tmp_path, has_breaking=True)
        summary = calls["outputs"]["summary"]

        visible = _visible_markdown(summary)
        assert "[pwned](https://evil.example)" not in visible
        assert "[x](https://evil.example)" not in visible
        # Content is preserved, inert, inside the code constructs.
        assert "legacy_id" in summary
        assert "/api/v1/jobs/{id}" in summary

    def test_no_breaking_summary_has_no_injection_surface(self, tmp_path: Path) -> None:
        """The clean-path summary interpolates only trusted constants.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        calls = _run_build_results(tmp_path, has_breaking=False)
        summary = calls["outputs"]["summary"]

        assert "evil.example" not in summary
        assert "No Breaking Changes" in summary

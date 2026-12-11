"""Tests for changelog fragment workflow detection and skeleton generation logic.

These tests exercise the same algorithms used in the workflow YAML,
reimplemented in Python to enable regression testing without a live
GitHub Actions environment.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

TESTS_DIR = Path(__file__).parent
REPO_ROOT = TESTS_DIR.parent.parent
OASDIFF_FIXTURES_DIR = REPO_ROOT / "tests" / "oasdiff"
BASE_SPEC = OASDIFF_FIXTURES_DIR / "base-spec.yaml"

CHANGELOG_WORKFLOW_PATH = (
    REPO_ROOT / ".github" / "workflows" / "openapi-changelog-fragment.yml"
)
DETECTOR_WORKFLOW_PATH = (
    REPO_ROOT / ".github" / "workflows" / "oasdiff-detect-breaking-changes.yml"
)

# oasdiff v1.18.5 serializes checker.Level as int: ERR=3, WARN=2, INFO=1
LEVEL_WARN = 2


def _jq_available() -> bool:
    """Whether the jq binary is installed.

    Skipif decorators evaluate this at import time, so this must never
    raise on runners without the binary.

    Returns:
        True if jq is on PATH.
    """
    return shutil.which("jq") is not None


def _oasdiff_available() -> bool:
    """Whether the oasdiff binary is installed.

    Skipif decorators evaluate this at import time, so this must never
    raise on runners without the binary.

    Returns:
        True if oasdiff is on PATH.
    """
    return shutil.which("oasdiff") is not None


def glob_match(pattern: str, filename: str) -> bool:
    """Port of the workflow's globMatch JS function.

    Args:
        pattern: Glob pattern (e.g. "openapi/*.yaml").
        filename: File path to test against the pattern.

    Returns:
        Whether the filename matches the pattern.
    """
    parts = pattern.split("*")
    escaped = [re.escape(s) for s in parts]
    regex = "[^/]*".join(escaped)
    return bool(re.fullmatch(regex, filename))


def classify_spec_changes(
    files: list[dict[str, Any]],
    spec_paths: str,
) -> list[dict[str, str]]:
    """Port of the workflow's changedSpecs detection logic.

    Args:
        files: List of file objects with filename, status, and optional
            previous_filename (matching GitHub's pull request files API).
        spec_paths: Glob pattern for OpenAPI spec files.

    Returns:
        List of changed spec objects with path, status, and optional
        previous_path.
    """
    changed_specs: list[dict[str, str]] = []
    for f in files:
        status = f["status"]
        if status not in ("added", "modified", "removed", "renamed"):
            continue

        if status == "renamed":
            old_matches = bool(
                f.get("previous_filename")
                and glob_match(spec_paths, f["previous_filename"])
            )
            new_matches = glob_match(spec_paths, f["filename"])
            if old_matches and not new_matches:
                changed_specs.append(
                    {"path": f["previous_filename"], "status": "removed"}
                )
            elif not old_matches and new_matches:
                changed_specs.append({"path": f["filename"], "status": "added"})
            elif old_matches and new_matches:
                changed_specs.append(
                    {
                        "path": f["filename"],
                        "previous_path": f["previous_filename"],
                        "status": "renamed",
                    }
                )
        elif glob_match(spec_paths, f["filename"]):
            changed_specs.append({"path": f["filename"], "status": status})

    return changed_specs


class TestGlobMatch:
    """Tests for the glob matching function used in spec detection."""

    def test_exact_match(self) -> None:
        """Spec file in the configured directory matches."""
        assert glob_match("openapi/*.yaml", "openapi/v1.yaml")

    def test_no_match_different_dir(self) -> None:
        """File in a different directory does not match."""
        assert not glob_match("openapi/*.yaml", "docs/v1.yaml")

    def test_no_match_nested(self) -> None:
        """Wildcard does not cross directory boundaries."""
        assert not glob_match("openapi/*.yaml", "openapi/sub/v1.yaml")

    def test_wildcard_extension(self) -> None:
        """Bare wildcard matches any filename in the directory."""
        assert glob_match("openapi/*", "openapi/spec.json")

    def test_dots_escaped(self) -> None:
        """Dots in the pattern are literal, not regex wildcards."""
        assert not glob_match("openapi/*.yaml", "openapi/v1-yaml")


class TestSpecChangeDetection:
    """Tests for spec change classification including renames."""

    def test_added_spec(self) -> None:
        """Added spec file is detected."""
        files = [{"filename": "openapi/v2.yaml", "status": "added"}]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert result == [{"path": "openapi/v2.yaml", "status": "added"}]

    def test_modified_spec(self) -> None:
        """Modified spec file is detected."""
        files = [{"filename": "openapi/v1.yaml", "status": "modified"}]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert result == [{"path": "openapi/v1.yaml", "status": "modified"}]

    def test_removed_spec(self) -> None:
        """Removed spec file is detected."""
        files = [{"filename": "openapi/v1.yaml", "status": "removed"}]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert result == [{"path": "openapi/v1.yaml", "status": "removed"}]

    def test_renamed_out_of_spec_paths(self) -> None:
        """Rename from openapi/ to docs/ should be classified as removed."""
        files = [
            {
                "filename": "docs/v1.yaml",
                "previous_filename": "openapi/v1.yaml",
                "status": "renamed",
            }
        ]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert result == [{"path": "openapi/v1.yaml", "status": "removed"}]

    def test_renamed_into_spec_paths(self) -> None:
        """Rename from docs/ to openapi/ should be classified as added."""
        files = [
            {
                "filename": "openapi/v1.yaml",
                "previous_filename": "docs/v1.yaml",
                "status": "renamed",
            }
        ]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert result == [{"path": "openapi/v1.yaml", "status": "added"}]

    def test_renamed_within_spec_paths(self) -> None:
        """Rename within openapi/ should preserve both paths."""
        files = [
            {
                "filename": "openapi/v2.yaml",
                "previous_filename": "openapi/v1.yaml",
                "status": "renamed",
            }
        ]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert result == [
            {
                "path": "openapi/v2.yaml",
                "previous_path": "openapi/v1.yaml",
                "status": "renamed",
            }
        ]

    def test_renamed_neither_matches(self) -> None:
        """Rename between non-spec dirs should produce no changes."""
        files = [
            {
                "filename": "docs/v1.yaml",
                "previous_filename": "archive/v1.yaml",
                "status": "renamed",
            }
        ]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert not result

    def test_non_spec_file_ignored(self) -> None:
        """Non-spec file modifications are excluded."""
        files = [{"filename": "README.md", "status": "modified"}]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert not result

    def test_fragment_file_not_in_specs(self) -> None:
        """Fragment files outside spec paths are excluded."""
        files = [{"filename": "api_changelog/fragments/fix.yaml", "status": "added"}]
        result = classify_spec_changes(files, "openapi/*.yaml")
        assert not result


class TestSkeletonBreakingDetection:
    """The skeleton's ``breaking:`` flag must treat WARN findings as breaking.

    Taxonomy Category 2 (handbook api-lifecycle-policy) classifies removing
    ANY response field — required, optional, or deprecated — as breaking, and
    the detector enforces exactly that via ``--fail-on WARN`` (ansible/actions
    #161). The skeleton generator must gate on the same threshold: a PR the
    detector blocks must not receive a skeleton claiming ``breaking: false``
    with no migration guidance (AAP-105560).

    oasdiff v1.18.5 serializes checker.Level as an integer (ERR=3, WARN=2,
    INFO=1), not a string. These tests extract the threshold from the shipped
    workflow YAML, so a regression in the workflow itself fails CI.
    """

    @classmethod
    def _breaking_threshold(cls) -> int:
        """Read the jq level threshold from the shipped changelog workflow.

        Returns:
            The ``N`` in ``select(.level >= N)`` as written in
            ``openapi-changelog-fragment.yml``.
        """
        match = re.search(
            r"select\(\.level >= (\d+)\)", CHANGELOG_WORKFLOW_PATH.read_text()
        )
        assert match, "no `select(.level >= N)` found in changelog workflow"
        return int(match.group(1))

    @classmethod
    def _run_jq_breaking_count(cls, oasdiff_json: list[dict[str, Any]]) -> int:
        """Count breaking findings using the workflow's actual jq filter.

        Args:
            oasdiff_json: oasdiff ``changelog --format json`` output.

        Returns:
            The number of findings the workflow would classify as breaking.
        """
        threshold = cls._breaking_threshold()
        result = subprocess.run(
            [  # noqa: S607
                "jq",
                "-r",
                f"[.[] | select(.level >= {threshold})] | length",
            ],
            input=json.dumps(oasdiff_json),
            capture_output=True,
            text=True,
            check=True,
        )
        return int(result.stdout.strip())

    def test_workflow_threshold_includes_warn(self) -> None:
        """WARN (level 2) findings must count as breaking in the skeleton."""
        assert self._breaking_threshold() <= LEVEL_WARN

    def test_detector_and_generator_thresholds_aligned(self) -> None:
        """Whatever the detector fails on, the generator must call breaking.

        The detector runs ``oasdiff breaking --fail-on WARN`` (WARN=2); the
        generator's jq threshold must select the same set of findings.
        """
        match = re.search(r"--fail-on (\w+)", DETECTOR_WORKFLOW_PATH.read_text())
        assert match, "no --fail-on found in detector workflow"
        # oasdiff levels: ERR=3, WARN=2, INFO=1
        detector_threshold = {"ERR": 3, "WARN": 2, "INFO": 1}[match.group(1)]
        assert self._breaking_threshold() == detector_threshold

    @pytest.mark.skipif(not _jq_available(), reason="jq not installed")
    def test_error_level_detected(self) -> None:
        """ERR (level=3) findings are counted as breaking."""
        changes = [
            {
                "id": "api-path-removed-without-deprecation",
                "level": 3,
                "text": "API path removed",
                "path": "/api/v1/adhoc",
            }
        ]
        assert self._run_jq_breaking_count(changes) == 1

    @pytest.mark.skipif(not _jq_available(), reason="jq not installed")
    def test_warn_level_is_breaking(self) -> None:
        """WARN (level=2) findings are counted as breaking.

        The detector blocks these (e.g. removing an optional response field,
        taxonomy Category 2), so the skeleton must agree.
        """
        changes = [
            {
                "id": "response-optional-property-removed",
                "level": 2,
                "text": "Optional property removed",
                "path": "/api/v1/users",
            }
        ]
        assert self._run_jq_breaking_count(changes) == 1

    @pytest.mark.skipif(not _jq_available(), reason="jq not installed")
    def test_info_level_not_breaking(self) -> None:
        """INFO (level=1) additive changes are not breaking."""
        changes = [
            {
                "id": "api-path-added",
                "level": 1,
                "text": "API path added",
                "path": "/api/v1/users",
            }
        ]
        assert self._run_jq_breaking_count(changes) == 0

    @pytest.mark.skipif(not _jq_available(), reason="jq not installed")
    def test_mixed_levels(self) -> None:
        """WARN and ERR findings count as breaking; INFO does not."""
        changes: list[dict[str, Any]] = [
            {"id": "api-path-added", "level": 1, "text": "Added"},
            {"id": "response-optional-property-removed", "level": 2, "text": "Warn"},
            {"id": "api-path-removed-without-deprecation", "level": 3, "text": "Err"},
        ]
        expected = sum(c["level"] >= LEVEL_WARN for c in changes)
        assert self._run_jq_breaking_count(changes) == expected

    @pytest.mark.skipif(not _oasdiff_available(), reason="oasdiff CLI not installed")
    def test_optional_field_removal_produces_breaking_skeleton(self) -> None:
        """AAP-105560 repro: removing an optional response field is breaking.

        The same spec pair the detector blocks on
        (test_detects_optional_field_removal) must also yield a breaking
        skeleton through the generator's threshold.
        """
        result = subprocess.run(
            [  # noqa: S607
                "oasdiff",
                "changelog",
                str(BASE_SPEC),
                str(OASDIFF_FIXTURES_DIR / "breaking-remove-optional-field.yaml"),
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        changes = json.loads(result.stdout)
        assert changes, "expected changelog findings for optional field removal"
        assert all(c["level"] == LEVEL_WARN for c in changes)
        assert self._run_jq_breaking_count(changes) == len(changes)

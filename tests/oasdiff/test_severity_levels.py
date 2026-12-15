"""Tests for the oasdiff severity overrides that align the gate with policy.

The breaking-change gate must match the handbook's breaking-change policy
(api-lifecycle-policy.md), not oasdiff 1.18.5's defaults:

* Adding a genuinely-new response enum value is non-breaking
  (Additive Schema Changes) — the WARN-level rule must not block.
* Adding a new ``oneOf`` alternative to a response union keeps oasdiff's
  default ERR level and blocks. The Category 4 exception only applies
  when the new alternative does not overlap existing ones (criterion 3:
  "exactly one alternative must match"), which oasdiff cannot verify, so
  every ``oneOf`` addition goes through the approval label.
* Removing a value from a response enum must be flagged (Category 5
  detection column: "flags spec removal") — the info-level rule must
  block, since info findings never surface in ``breaking`` output.

The overrides are shipped inline (heredoc) in both workflows so they
travel with the pin consumers use; ``config/oasdiff-severity-levels.txt``
is the reference copy these tests keep in sync.

The node-harness pattern in this package deliberately mirrors the
changelog commenter tests; pylint's duplicate-code check fires on the
shared shape, so it is disabled for this module.
"""

# pylint: disable=duplicate-code

import re
import subprocess
from pathlib import Path

import pytest
import yaml

TESTS_DIR = Path(__file__).parent
REPO_ROOT = TESTS_DIR.parent.parent
CONFIG_PATH = REPO_ROOT / "config" / "oasdiff-severity-levels.txt"
DETECTOR_WORKFLOW_PATH = (
    REPO_ROOT / ".github" / "workflows" / "oasdiff-detect-breaking-changes.yml"
)
CHANGELOG_WORKFLOW_PATH = (
    REPO_ROOT / ".github" / "workflows" / "openapi-changelog-fragment.yml"
)
SEVERITY_FLAG = "--severity-levels /tmp/oasdiff-severity-levels.txt"
BASE_SPEC = TESTS_DIR / "base-spec.yaml"

EXPECTED_RULES = {
    "response-property-enum-value-added": "info",
    "response-property-enum-value-removed": "warn",
}

# Each line in a severity-levels file is exactly "<rule-id> <level>".
RULE_FIELDS = 2


def _oasdiff_available() -> bool:
    try:
        result = subprocess.run(
            ["oasdiff", "--help"],
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return False
    return result.returncode == 0


def _parse_rules(text: str) -> dict[str, str]:
    """Parse ``<rule-id> <level>`` lines into a mapping.

    Blank lines are skipped; any other non-conforming line fails loudly
    rather than being silently dropped.

    Args:
        text: The severity-levels file or heredoc content.

    Returns:
        Mapping of oasdiff rule id to severity level.
    """
    rules: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        assert len(parts) == RULE_FIELDS, f"malformed severity line: {line!r}"
        rules[parts[0]] = parts[1]
    return rules


def _heredoc_rules(workflow_path: Path) -> dict[str, str]:
    """Extract the severity heredoc from a workflow's run steps.

    Args:
        workflow_path: Path to the workflow YAML file.

    Returns:
        Mapping of oasdiff rule id to severity level declared inline.
    """
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))  # type: ignore[no-untyped-call]
    found: dict[str, str] = {}
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            run_text = step.get("run", "")
            match = re.search(
                r"cat > /tmp/oasdiff-severity-levels\.txt <<'EOF'\n(.*?)\nEOF",
                run_text,
                re.DOTALL,
            )
            if match:
                rules = _parse_rules(match.group(1))
                assert not found or found == rules, (
                    f"multiple conflicting severity override blocks in "
                    f"{workflow_path.name}"
                )
                found = rules
    return found


def test_config_file_declares_expected_rules() -> None:
    """The reference config carries exactly the policy overrides."""
    assert _parse_rules(CONFIG_PATH.read_text(encoding="utf-8")) == EXPECTED_RULES


def test_detector_workflow_severity_heredoc_matches_config() -> None:
    """The detector workflow's inline overrides match the config file."""
    rules = _heredoc_rules(DETECTOR_WORKFLOW_PATH)
    assert rules, "no severity heredoc found in the detector workflow"
    assert rules == EXPECTED_RULES


def test_changelog_workflow_severity_heredoc_matches_config() -> None:
    """The skeleton generator's inline overrides match the config file."""
    rules = _heredoc_rules(CHANGELOG_WORKFLOW_PATH)
    assert rules, "no severity heredoc found in the changelog workflow"
    assert rules == EXPECTED_RULES


def test_both_workflows_pass_severity_levels_flag() -> None:
    """Both oasdiff invocations pass the overrides file.

    Applying the overrides to only the detector recreates the
    detector/skeleton disagreement fixed in ansible/actions#179
    (AAP-105560): the detector passes while the generated skeleton
    counts the same finding as breaking.
    """
    detector_text = DETECTOR_WORKFLOW_PATH.read_text(encoding="utf-8")
    changelog_text = CHANGELOG_WORKFLOW_PATH.read_text(encoding="utf-8")
    assert SEVERITY_FLAG in detector_text
    assert SEVERITY_FLAG in changelog_text


@pytest.mark.skipif(not _oasdiff_available(), reason="oasdiff CLI not installed")
class TestSeverityOverrideBehavior:
    """Gate behavior with the overrides, against pinned oasdiff behavior.

    Each ``without overrides`` case documents the default the override
    exists to change, so a future oasdiff bump that shifts a rule's
    default level is caught by these tests rather than discovered in a
    consuming repo's CI.
    """

    def _breaking(
        self,
        base: Path,
        revised: Path,
        *,
        with_overrides: bool = True,
    ) -> bool:
        """Run the detector workflow's oasdiff command and report blocking.

        Args:
            base: Path to the baseline spec.
            revised: Path to the revised spec.
            with_overrides: Whether to pass the severity-levels file,
                mirroring the workflow.

        Returns:
            True when the command exits 1 (breaking), False when it
            exits 0 (clean).
        """
        cmd = [
            "oasdiff",
            "breaking",
            str(base),
            str(revised),
            "--format",
            "json",
            "--fail-on",
            "WARN",
        ]
        if with_overrides:
            cmd += ["--severity-levels", str(CONFIG_PATH)]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert result.returncode in (0, 1), result.stderr
        return result.returncode == 1

    def test_enum_add_passes_with_overrides(self) -> None:
        """A genuinely-new response enum value does not block (AC #1)."""
        assert not self._breaking(BASE_SPEC, TESTS_DIR / "nonbreaking-enum-add.yaml")

    @pytest.mark.parametrize("with_overrides", [True, False])
    def test_oneof_union_add_blocks(self, *, with_overrides: bool) -> None:
        """A new property-level oneOf alternative blocks.

        oasdiff cannot tell an overlapping alternative (which makes
        previously valid responses ambiguous under oneOf) from a
        non-overlapping one, so the rule stays at its default ERR level
        and the approval label carries the non-overlap check.

        Args:
            with_overrides: Whether to pass the severity-levels file.
        """
        assert self._breaking(
            TESTS_DIR / "union-base.yaml",
            TESTS_DIR / "oneof-union-add.yaml",
            with_overrides=with_overrides,
        )

    @pytest.mark.parametrize("with_overrides", [True, False])
    def test_oneof_top_level_union_add_blocks(self, *, with_overrides: bool) -> None:
        """A new top-level response-body oneOf alternative blocks.

        Args:
            with_overrides: Whether to pass the severity-levels file.
        """
        assert self._breaking(
            TESTS_DIR / "union-top-base.yaml",
            TESTS_DIR / "oneof-top-union-add.yaml",
            with_overrides=with_overrides,
        )

    def test_anyof_add_passes_with_and_without_overrides(self) -> None:
        """An anyOf addition passes regardless: oasdiff 1.18.5 has no rule.

        Unlike oneOf, anyOf allows multiple alternatives to match, so an
        overlapping addition cannot invalidate a previously valid response.
        """
        revised = TESTS_DIR / "nonbreaking-anyof-add.yaml"
        base = TESTS_DIR / "union-anyof-base.yaml"
        assert not self._breaking(base, revised, with_overrides=True)
        assert not self._breaking(base, revised, with_overrides=False)

    def test_enum_removal_blocks_with_overrides(self) -> None:
        """Response enum spec removal blocks the check (AC #2)."""
        assert self._breaking(BASE_SPEC, TESTS_DIR / "breaking-enum-removal.yaml")

    @pytest.mark.parametrize(
        "fixture",
        [
            "breaking-remove-endpoint.yaml",
            "breaking-remove-field.yaml",
            "breaking-remove-optional-field.yaml",
            "breaking-required-field.yaml",
        ],
    )
    def test_existing_breaking_fixtures_still_block(self, fixture: str) -> None:
        """Genuine breaking changes still block with overrides (AC #4).

        Args:
            fixture: Breaking-change fixture to compare against base.
        """
        assert self._breaking(BASE_SPEC, TESTS_DIR / fixture)

    def test_enum_add_blocks_without_overrides(self) -> None:
        """Without overrides, oasdiff's default WARN rule blocks enum adds."""
        assert self._breaking(
            BASE_SPEC,
            TESTS_DIR / "nonbreaking-enum-add.yaml",
            with_overrides=False,
        )

    def test_enum_removal_passes_without_overrides(self) -> None:
        """Without overrides, enum spec removal passes silently.

        This is the silent miss the warn upgrade exists to fix: info
        findings never appear in ``breaking`` output at any
        ``--fail-on`` setting.
        """
        assert not self._breaking(
            BASE_SPEC,
            TESTS_DIR / "breaking-enum-removal.yaml",
            with_overrides=False,
        )

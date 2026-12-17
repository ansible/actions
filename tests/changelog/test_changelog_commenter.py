"""Tests for the changelog fragment PR commenter workflow.

These tests run the actual JavaScript from the workflow YAML under node
with mocked GitHub API clients, so the production script is exercised
directly rather than through a Python port.

Covers pagination of the comment/PR listing APIs (marker comments and
fork-PR resolution past the first results page) and the changed-specs
footer rendering.
"""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml

NODE = shutil.which("node")

WORKFLOW_PATH = (
    Path(__file__).resolve().parents[2]
    / ".github"
    / "workflows"
    / "openapi-post-changelog-comment.yml"
)

MARKER = "<!-- openapi-changelog-fragment-check -->"
MARKER_COMMENT_ID = 5555
MATCHED_PR_NUMBER = 42
# 121 mocked items at per_page 100 take 2 requests (5 at the default 30).
EXPECTED_PAGE_REQUESTS = 2

_HARNESS = r"""
const calls = {
  created: [],
  updated: [],
  deleted: [],
  pages: { listComments: 0, pullsList: 0 },
};
const state = { comments: __COMMENTS__, prs: __PRS__ };
// GitHub REST APIs default to 30 items per page when per_page is unset.
const DEFAULT_PAGE_SIZE = 30;
const pageSize = (opts) => opts.per_page || DEFAULT_PAGE_SIZE;

const core = {
  info: () => {},
  warning: (m) => { calls.lastWarning = m; },
  setFailed: (m) => { calls.failed = m; },
};

const rest = {
  issues: {
    listComments: async (opts) => {
      calls.pages.listComments += 1;
      const page = opts.page || 1;
      const start = (page - 1) * pageSize(opts);
      return { data: state.comments.slice(start, start + pageSize(opts)) };
    },
    createComment: async (opts) => {
      calls.created.push(opts);
      return { data: { id: 999 } };
    },
    updateComment: async (opts) => {
      calls.updated.push(opts);
      return { data: { id: opts.comment_id } };
    },
    deleteComment: async (opts) => { calls.deleted.push(opts); },
  },
  pulls: {
    list: async (opts) => {
      calls.pages.pullsList += 1;
      const page = opts.page || 1;
      const start = (page - 1) * pageSize(opts);
      return { data: state.prs.slice(start, start + pageSize(opts)) };
    },
  },
};

// Mirrors octokit's github.paginate: fetches pages until a short page.
const github = {
  rest,
  paginate: async (fn, opts) => {
    const out = [];
    let page = 1;
    for (;;) {
      const res = await fn({ ...opts, page });
      out.push(...res.data);
      if (res.data.length < pageSize(opts)) break;
      page++;
    }
    return out;
  },
};

const context = __CONTEXT__;

(async () => {
__SCRIPT__
})().then(() => {
  console.log('__CALLS__' + JSON.stringify(calls));
}).catch((e) => {
  console.error(e && e.stack ? e.stack : e);
  process.exit(1);
});
"""


@dataclass
class ApiState:
    """Mocked GitHub API responses for the commenter harness.

    Attributes:
        comments: Comments returned by the mocked listComments API.
        prs: PRs returned by the mocked pulls.list API.
        pull_requests: workflow_run.pull_requests entries; an empty list
            forces the head-SHA fallback lookup.
        skeleton: Optional changelog-skeleton.yaml contents.
    """

    comments: list[dict[str, Any]] = field(default_factory=list)
    prs: list[dict[str, Any]] = field(default_factory=list)
    pull_requests: list[dict[str, int]] = field(
        default_factory=lambda: [{"number": MATCHED_PR_NUMBER}]
    )
    skeleton: str | None = None


def _extract_script() -> str:
    """Extract the commenter script from the workflow YAML.

    Returns:
        The github-script JavaScript for the "Post or update PR comment"
        step.
    """
    workflow = yaml.safe_load(  # type: ignore[no-untyped-call]
        WORKFLOW_PATH.read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["comment"]["steps"]
    return str(
        next(
            step["with"]["script"]
            for step in steps
            if step.get("name") == "Post or update PR comment"
        )
    )


def run_commenter(  # pylint: disable=inconsistent-return-statements
    tmp_path: Path,
    results: dict[str, Any],
    api: ApiState | None = None,
) -> dict[str, Any]:
    """Run the commenter script under node with mocked GitHub clients.

    pytest.fail() calls below raise (NoReturn), but pylint cannot infer
    that, hence the inconsistent-return-statements suppression.

    Args:
        tmp_path: Temporary directory for results/skeleton fixtures and
            the generated harness.
        results: Contents of changelog-results.json.
        api: Mocked API responses and workflow_run context overrides.

    Returns:
        Parsed record of API calls the script made.
    """
    if api is None:
        api = ApiState()
    assert NODE is not None, "node is required by these tests"

    (tmp_path / "changelog-results.json").write_text(
        json.dumps(results), encoding="utf-8"
    )
    if api.skeleton is not None:
        (tmp_path / "changelog-skeleton.yaml").write_text(
            api.skeleton, encoding="utf-8"
        )

    context = {
        "payload": {
            "workflow_run": {
                "id": 1234,
                "head_sha": "abc123def456",
                "head_branch": "feature-branch",
                "head_repository": {"full_name": "ansible/actions"},
                "pull_requests": api.pull_requests,
            }
        },
        "repo": {"owner": "ansible", "repo": "actions"},
    }

    harness = (
        _HARNESS.replace("__COMMENTS__", json.dumps(api.comments))
        .replace("__PRS__", json.dumps(api.prs))
        .replace("__CONTEXT__", json.dumps(context))
        .replace("__SCRIPT__", _extract_script())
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
        pytest.fail(
            f"Commenter script crashed under node:\n{proc.stderr}\n{proc.stdout}"
        )
    for line in proc.stdout.splitlines():
        if line.startswith("__CALLS__"):
            return json.loads(  # type: ignore[no-any-return]
                line[len("__CALLS__") :]
            )
    pytest.fail(f"No __CALLS__ marker in node output:\n{proc.stdout}")


def _filler_comments(count: int) -> list[dict[str, Any]]:
    """Generate unrelated PR comments to fill API result pages.

    Args:
        count: Number of filler comments to generate.

    Returns:
        List of comment objects with distinct ids and bodies.
    """
    return [{"id": 1000 + i, "body": f"comment {i}"} for i in range(count)]


pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


class TestCommenter:
    """Comment lookup, PR resolution, and body rendering."""

    def test_changed_specs_footer_renders_paths(self, tmp_path: Path) -> None:
        """Footer lists spec paths instead of [object Object].

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        results = {
            "has_spec_changes": True,
            "has_fragment": True,
            "validation_passed": True,
            "validation_errors": {},
            "skeleton_generated": False,
            "fragment_paths": ["api_changelog/fragments/frag.yaml"],
            "changed_specs": [
                {"path": "openapi/v1.yaml", "status": "modified"},
                {"path": "openapi/v2.yaml", "status": "added"},
            ],
        }
        calls = run_commenter(tmp_path, results)
        assert calls["created"], "expected a comment to be created"
        body = calls["created"][0]["body"]

        assert "[object Object]" not in body
        assert "openapi/v1.yaml" in body
        assert "openapi/v2.yaml" in body

    def test_updates_marker_comment_beyond_first_page(self, tmp_path: Path) -> None:
        """Marker comment past 100 comments is found and updated.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        marker_comment = {
            "id": MARKER_COMMENT_ID,
            "body": f"{MARKER}\n\nold comment body",
        }
        comments = [*_filler_comments(120), marker_comment]
        results = {
            "has_spec_changes": True,
            "has_fragment": True,
            "validation_passed": True,
            "validation_errors": {},
            "skeleton_generated": False,
            "fragment_paths": ["api_changelog/fragments/frag.yaml"],
            "changed_specs": [],
        }
        calls = run_commenter(tmp_path, results, ApiState(comments=comments))

        assert not calls["created"], "should not duplicate the marker comment"
        assert len(calls["updated"]) == 1
        assert calls["updated"][0]["comment_id"] == MARKER_COMMENT_ID
        # 121 comments must be fetched in 2 requests, not 5 (per_page: 100).
        assert calls["pages"]["listComments"] == EXPECTED_PAGE_REQUESTS

    def test_resolves_pr_number_beyond_first_page(self, tmp_path: Path) -> None:
        """Fork PR is resolved when the match is past 100 open PRs.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        matching_pr = {
            "number": MATCHED_PR_NUMBER,
            "head": {
                "sha": "abc123def456",
                "ref": "feature-branch",
                "repo": {"full_name": "ansible/actions"},
            },
        }
        filler_prs = [
            {
                "number": 1000 + i,
                "head": {
                    "sha": f"filler{i}",
                    "ref": f"filler-{i}",
                    "repo": {"full_name": "ansible/actions"},
                },
            }
            for i in range(120)
        ]
        results = {
            "has_spec_changes": True,
            "has_fragment": True,
            "validation_passed": True,
            "validation_errors": {},
            "skeleton_generated": False,
            "fragment_paths": ["api_changelog/fragments/frag.yaml"],
            "changed_specs": [],
        }
        calls = run_commenter(
            tmp_path,
            results,
            ApiState(prs=[*filler_prs, matching_pr], pull_requests=[]),
        )

        assert calls["created"], "expected a comment on the resolved PR"
        assert calls["created"][0]["issue_number"] == MATCHED_PR_NUMBER
        # 121 PRs must be fetched in 2 requests, not 5 (per_page: 100).
        assert calls["pages"]["pullsList"] == EXPECTED_PAGE_REQUESTS

    def test_cleanup_deletes_stale_comment_beyond_first_page(
        self, tmp_path: Path
    ) -> None:
        """Stale comment cleanup finds the marker past 100 comments.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        marker_comment = {
            "id": MARKER_COMMENT_ID,
            "body": f"{MARKER}\n\nstale",
        }
        comments = [*_filler_comments(120), marker_comment]
        results: dict[str, Any] = {
            "has_spec_changes": False,
            "has_fragment": False,
            "validation_passed": None,
            "validation_errors": {},
            "skeleton_generated": False,
            "fragment_paths": [],
            "changed_specs": [],
        }
        calls = run_commenter(tmp_path, results, ApiState(comments=comments))

        assert len(calls["deleted"]) == 1
        assert calls["deleted"][0]["comment_id"] == MARKER_COMMENT_ID
        # 121 comments must be fetched in 2 requests, not 5 (per_page: 100).
        assert calls["pages"]["listComments"] == EXPECTED_PAGE_REQUESTS


def _visible_markdown(body: str) -> str:
    """Strip code constructs from a comment body.

    Approximates what GitHub renders outside code spans and fenced blocks,
    so tests can assert that attacker-controlled content (fragment
    filenames, validation messages, skeleton text) cannot break out of its
    code construct and inject live markup into the comment.

    Args:
        body: The full comment body posted by the commenter.

    Returns:
        The body with fenced blocks and inline code spans removed.
    """
    stripped = re.sub(r"(`{3,})[\s\S]*?\n?\1", "", body)
    stripped = re.sub(r"(`{2,})[\s\S]*?\1", "", stripped)
    stripped = re.sub(r"`[^`\n]*`", "", stripped)
    return stripped


class TestMarkdownEscaping:
    """Fragment paths, error text, and skeletons must not inject markup.

    The commenter posts with ``pull-requests: write`` as the bot account.
    Everything interpolated into the body — fragment filenames, validation
    error messages, skeleton content — originates from the PR, so a crafted
    filename or YAML value must not be able to escape its code construct
    and render live links, headings, or other markup.
    """

    def test_fragment_path_cannot_escape_code_span(self, tmp_path: Path) -> None:
        """A backtick in a fragment path cannot inject live markup.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        evil = "frag` — [pwned](https://evil.example) `x"
        results = {
            "has_spec_changes": True,
            "has_fragment": True,
            "validation_passed": True,
            "validation_errors": {},
            "skeleton_generated": False,
            "fragment_paths": [evil, "api_changelog/fragments/ok.yaml"],
            "changed_specs": [],
        }
        calls = run_commenter(tmp_path, results)
        body = calls["created"][0]["body"]

        visible = _visible_markdown(body)
        assert "[pwned](https://evil.example)" not in visible
        assert "frag" in body
        assert "ok.yaml" in body

    def test_validation_error_text_cannot_inject_markup(self, tmp_path: Path) -> None:
        """Error messages and their file paths render inertly.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        evil_error = "schema validation failed [pwned](https://evil.example) `code`"
        results = {
            "has_spec_changes": True,
            "has_fragment": True,
            "validation_passed": False,
            "validation_errors": {"evil`frag.yaml": [evil_error]},
            "skeleton_generated": False,
            "fragment_paths": [],
            "changed_specs": [],
        }
        calls = run_commenter(tmp_path, results)
        body = calls["created"][0]["body"]

        visible = _visible_markdown(body)
        assert "[pwned](https://evil.example)" not in visible
        assert "evil" in body
        assert "schema validation failed" in body

    def test_skeleton_cannot_close_code_fence(self, tmp_path: Path) -> None:
        """A skeleton containing a fence cannot break out of its block.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        skeleton = (
            "title: frag\n```\n## INJECTED HEADING\n[pwned](https://evil.example)\n"
        )
        results: dict[str, Any] = {
            "has_spec_changes": True,
            "has_fragment": False,
            "validation_passed": None,
            "validation_errors": {},
            "skeleton_generated": True,
            "fragment_paths": [],
            "changed_specs": [],
        }
        calls = run_commenter(tmp_path, results, ApiState(skeleton=skeleton))
        body = calls["created"][0]["body"]

        visible = _visible_markdown(body)
        assert "[pwned](https://evil.example)" not in visible
        assert "INJECTED HEADING" not in visible
        # Content is preserved, inert, inside the fence.
        assert "INJECTED HEADING" in body

    def test_footer_spec_paths_cannot_inject_markup(self, tmp_path: Path) -> None:
        """A crafted spec path cannot escape the footer's code span.

        Args:
            tmp_path: Temporary directory for fixtures and the harness.
        """
        results = {
            "has_spec_changes": True,
            "has_fragment": True,
            "validation_passed": True,
            "validation_errors": {},
            "skeleton_generated": False,
            "fragment_paths": ["api_changelog/fragments/ok.yaml"],
            "changed_specs": [
                {"path": "openapi/v1.yaml", "status": "modified"},
                {"path": "evil`[x](https://evil.example)`spec.yaml", "status": "added"},
            ],
        }
        calls = run_commenter(tmp_path, results)
        body = calls["created"][0]["body"]

        visible = _visible_markdown(body)
        assert "[x](https://evil.example)" not in visible
        assert "openapi/v1.yaml" in body

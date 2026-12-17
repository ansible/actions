"""Exercise DVCS matching, input handling, pagination, and failures."""

import io
import json
from email.message import Message
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

import pytest

from dvcs import check_dvcs as checker


def environment() -> dict[str, str]:
    """Return a minimal valid action environment.

    Returns:
        Environment for a PR with no title or branch match.
    """
    return {
        "PULL_REQUEST": json.dumps(
            {"title": "fix", "head": {"ref": "feature"}, "number": 42}
        ),
        "GITHUB_REPOSITORY": "ansible/example",
        "GITHUB_TOKEN": "secret-token",
    }


@pytest.mark.parametrize(
    ("text", "allow", "expected"),
    [
        ("fix AAP-12 now", False, True),
        ("prefixAAP-12suffix", False, True),
        ("aap-12", True, False),
        ("ABC-12", False, False),
        ("[NO_JIRA]", True, True),
        ("[NO_JIRA]", False, False),
        ("AAP-", False, False),
        ("AAP-\uff11\uff12", False, False),
    ],
)
def test_matching(text: str, allow: bool, *, expected: bool) -> None:
    """Preserve substring and case-sensitive legacy rules.

    Args:
        text: Text to check.
        allow: Enable exemption.
        expected: Expected match.
    """
    assert checker.matches(text, allow_no_jira=allow) is expected


@pytest.mark.parametrize("field", ["title", "branch"])
def test_short_circuit(field: str) -> None:
    """Avoid networking when title or branch passes.

    Args:
        field: Field containing the key.
    """
    env = environment()
    env["PULL_REQUEST"] = json.dumps(
        {
            "title": "AAP-1" if field == "title" else "fix",
            "head": {"ref": "AAP-2" if field == "branch" else "feature"},
        }
    )
    with patch.object(checker, "urlopen") as opener:
        assert checker.validate(env)
    opener.assert_not_called()


def test_pagination() -> None:
    """Find a merge commit match beyond the first hundred commits."""
    first = [{"commit": {"message": "no key"}}] * 100
    second = [{"commit": {"message": "Merge branch AAP-123"}, "parents": [{}, {}]}]
    with patch.object(checker, "urlopen") as opener:
        opener.side_effect = [
            io.BytesIO(json.dumps(x).encode()) for x in (first, second)
        ]
        assert checker.validate(environment())
    assert opener.call_count == len((first, second))
    for page, call in enumerate(opener.call_args_list, 1):
        assert call.args[0].full_url.endswith(f"per_page=100&page={page}")
        assert call.args[0].get_header("Authorization") == "Bearer secret-token"
        assert call.kwargs == {"timeout": 15}


@pytest.mark.parametrize("count", [0, 1, 100])
def test_no_match(count: int) -> None:
    """Stop at an empty/short page or the documented API bound.

    Args:
        count: Number of commits per page.
    """
    with patch.object(checker, "urlopen") as opener:
        opener.side_effect = [
            io.BytesIO(json.dumps([{"commit": {"message": "fix"}}] * count).encode())
            for _ in range(3)
        ]
        assert not checker.validate(environment())
    assert opener.call_count == (3 if count == checker.PAGE_SIZE else 1)


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError(),
        URLError("offline"),
        HTTPError("url", 403, "denied", Message(), None),
    ],
)
def test_http_failure(failure: Exception) -> None:
    """Turn timeouts and HTTP failures into safe diagnostics.

    Args:
        failure: Simulated HTTP failure.
    """
    env = environment()
    with (
        patch.object(checker, "urlopen", side_effect=failure),
        pytest.raises(checker.ValidationError, match="request failed"),
    ):
        checker.validate(env)


@pytest.mark.parametrize(
    "payload", [b"not json", b"{}", b"[{}]", b'[ {"commit":{"message":null}} ]']
)
def test_bad_response(payload: bytes) -> None:
    """Reject malformed API responses.

    Args:
        payload: Invalid API response.
    """
    env = environment()
    with (
        patch.object(checker, "urlopen", return_value=io.BytesIO(payload)),
        pytest.raises(checker.ValidationError),
    ):
        checker.validate(env)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("PULL_REQUEST", ""),
        ("PULL_REQUEST", "null"),
        ("PULL_REQUEST", "{}"),
        ("PULL_REQUEST", '{"title":null,"head":{"ref":"x"}}'),
        ("ALLOW_NO_JIRA", "yes"),
        ("GITHUB_REPOSITORY", ""),
        ("GITHUB_API_URL", "http://example.com"),
        ("GITHUB_API_URL", "https://user:pass@example.com"),
    ],
)
def test_invalid_input(key: str, value: str) -> None:
    """Validate required inputs before sending requests.

    Args:
        key: Environment variable to change.
        value: Invalid value.
    """
    env = environment()
    env[key] = value
    with pytest.raises(checker.ValidationError):
        checker.validate(env)


@pytest.mark.parametrize("valid", [True, False])
def test_main(valid: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """Return conventional success and check failure exit codes.

    Args:
        valid: Validation result.
        monkeypatch: Pytest patch fixture.
    """
    monkeypatch.setattr(checker, "validate", MagicMock(return_value=valid))
    assert checker.main() == (0 if valid else 1)


def test_main_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Return an actionable input error without a traceback.

    Args:
        monkeypatch: Pytest patch fixture.
    """
    monkeypatch.setattr(
        checker, "validate", MagicMock(side_effect=checker.ValidationError("bad input"))
    )
    assert checker.main() == int("2")

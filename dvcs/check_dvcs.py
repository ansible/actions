"""Validate pull request references using the Jira DVCS matching rules."""

import json
import os
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

TIMEOUT = 15
PAGE_SIZE = 100
MAX_PAGES = 3  # GitHub exposes at most 250 commits per pull request.


class ValidationError(Exception):
    """Indicate invalid input or an unavailable GitHub response."""


def object_value(value: object) -> dict[str, object]:
    """Validate a JSON object.

    Args:
        value: Decoded JSON value.

    Returns:
        The validated object.

    Raises:
        ValidationError: If the value is not an object with string keys.
    """
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        msg = "Expected a JSON object"
        raise ValidationError(msg)
    return dict(value)


def matches(text: str, *, allow_no_jira: bool) -> bool:
    """Check for a case-sensitive AAP key or permitted exemption.

    Args:
        text: Title, branch name, or complete commit message.
        allow_no_jira: Whether NO_JIRA is accepted.

    Returns:
        Whether the text satisfies the check.
    """
    return bool(re.search(r"AAP-[0-9]+", text)) or (allow_no_jira and "NO_JIRA" in text)


def commits_match(base_url: str, token: str, *, allow_no_jira: bool) -> bool:
    """Search every available commit page until a match is found.

    Args:
        base_url: Trusted GitHub API pull request URL.
        token: Optional read-only GitHub token.
        allow_no_jira: Whether NO_JIRA is accepted.

    Returns:
        Whether any commit message matches, including merge commits.

    Raises:
        ValidationError: If an API response cannot be read or validated.
    """
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for page in range(1, MAX_PAGES + 1):
        request = Request(  # noqa: S310 - base URL validated before this call
            f"{base_url}/commits?per_page={PAGE_SIZE}&page={page}", headers=headers
        )
        try:
            with urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
                commits: object = json.load(response)
        except HTTPError as exc:
            msg = f"GitHub commits request failed (HTTP {exc.code})"
            raise ValidationError(msg) from None
        except (URLError, OSError, ValueError):
            msg = "GitHub commits request failed (network error, timeout, or invalid JSON)"
            raise ValidationError(msg) from None
        if not isinstance(commits, list):
            msg = "Expected a JSON array of commits"
            raise ValidationError(msg)
        for item in commits:
            message = object_value(object_value(item).get("commit")).get("message")
            if not isinstance(message, str):
                msg = "Expected a string commit message"
                raise ValidationError(msg)
            if matches(message, allow_no_jira=allow_no_jira):
                return True
        if len(commits) < PAGE_SIZE:
            return False
    return False


def validate(environment: dict[str, str]) -> bool:
    """Validate action inputs and check a pull request.

    Args:
        environment: Action environment variables.

    Returns:
        Whether the pull request satisfies the DVCS rules.

    Raises:
        ValidationError: If required input is missing or malformed.
    """
    allow = environment.get("ALLOW_NO_JIRA", "false")
    if allow not in {"true", "false"}:
        msg = "allow_no_jira must be true or false"
        raise ValidationError(msg)
    try:
        pull: object = json.loads(environment.get("PULL_REQUEST", ""))
    except ValueError:
        msg = "PULL_REQUEST must contain a pull request JSON object"
        raise ValidationError(msg) from None
    data = object_value(pull)
    title = data.get("title")
    branch = object_value(data.get("head")).get("ref")
    if not isinstance(title, str) or not isinstance(branch, str):
        msg = "PULL_REQUEST requires string title and head.ref fields"
        raise ValidationError(msg)
    if any(matches(text, allow_no_jira=allow == "true") for text in (title, branch)):
        return True
    repository = environment.get("GITHUB_REPOSITORY", "")
    number = data.get("number")
    api = environment.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    parsed = urlsplit(api)
    if (
        not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
        or not isinstance(number, int)
        or isinstance(number, bool)
        or number <= 0
    ):
        msg = "Commit lookup requires GITHUB_REPOSITORY and a positive PR number"
        raise ValidationError(msg)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or any((parsed.query, parsed.fragment))
    ):
        msg = "Commit lookup requires an HTTPS GITHUB_API_URL"
        raise ValidationError(msg)
    # Never send credentials to URLs supplied by pull request content.
    return commits_match(
        f"{api}/repos/{repository}/pulls/{number}",
        environment.get("GITHUB_TOKEN", ""),
        allow_no_jira=allow == "true",
    )


def main() -> int:
    """Run the checker with a concise diagnostic.

    Returns:
        Zero on success, one for a failed check, or two for invalid input/API failure.
    """
    try:
        valid = validate(dict(os.environ))
    except ValidationError as exc:
        sys.stderr.write(f"DVCS check failed: {exc}\n")
        return 2
    sys.stdout.write(
        "DVCS check passed\n" if valid else "No AAP key or permitted NO_JIRA found\n"
    )
    return 0 if valid else 1


if __name__ == "__main__":
    sys.exit(main())

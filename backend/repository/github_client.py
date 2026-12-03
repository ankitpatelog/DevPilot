from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests


# GitHub owner and repository names have different rules.
#
# This checks the owner format conservatively. GitHub remains the final
# authority on whether an owner or repository actually exists.
OWNER_PATTERN = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$"
)

REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class GitHubClientError(Exception):
    """Base exception for GitHub client errors."""


class InvalidGitHubURLError(GitHubClientError):
    """The supplied URL is not an accepted GitHub repository URL."""


class GitHubAPIError(GitHubClientError):
    """The GitHub API request failed."""


@dataclass(frozen=True)
class GitHubRepository:
    """The normalized identity of a GitHub repository."""

    owner: str
    name: str
    canonical_url: str


@dataclass(frozen=True)
class GitHubRepositoryMetadata:
    """Public metadata returned by the GitHub API."""

    owner: str
    name: str
    canonical_url: str
    default_branch: str
    size_kb: int
    description: str | None


def parse_github_url(url: str) -> GitHubRepository:
    """
    Parse and normalize an HTTPS GitHub repository URL.

    Accepted examples:
        https://github.com/owner/repository
        https://github.com/owner/repository/
        https://github.com/owner/repository.git

    SSH URLs, query strings, fragments, ports and URLs pointing to
    repository subpages are not accepted.
    """
    value = url.strip()

    if not value:
        raise InvalidGitHubURLError("Repository URL cannot be empty.")

    # Reject characters urlsplit may otherwise strip or interpret.
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise InvalidGitHubURLError(
            "Repository URL contains invalid control characters."
        )

    if "\\" in value:
        raise InvalidGitHubURLError(
            "Repository URL cannot contain backslashes."
        )

    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
        username = parsed.username
        password = parsed.password
    except ValueError as exc:
        raise InvalidGitHubURLError("Repository URL is malformed.") from exc

    if parsed.scheme.lower() != "https":
        raise InvalidGitHubURLError(
            "Repository URL must use HTTPS."
        )

    if hostname is None or hostname.lower() != "github.com":
        raise InvalidGitHubURLError(
            "Only github.com repository URLs are supported."
        )

    if username is not None or password is not None or port is not None:
        raise InvalidGitHubURLError(
            "Credentials and explicit ports are not allowed in the URL."
        )

    if parsed.query or parsed.fragment:
        raise InvalidGitHubURLError(
            "Repository URL cannot contain a query string or fragment."
        )

    # Only remove trailing slashes. Do not silently accept extra path parts
    # or encoded characters.
    path = parsed.path.rstrip("/")

    if not path.startswith("/"):
        raise InvalidGitHubURLError("Repository URL has an invalid path.")

    parts = path[1:].split("/")

    if len(parts) != 2 or not all(parts):
        raise InvalidGitHubURLError(
            "Repository URL must contain exactly an owner and repository."
        )

    owner, repository = parts

    if repository.endswith(".git"):
        repository = repository[:-4]

    if not OWNER_PATTERN.fullmatch(owner) or "--" in owner:
        raise InvalidGitHubURLError("Invalid GitHub owner name.")

    if (
        not REPOSITORY_PATTERN.fullmatch(repository)
        or repository in {".", ".."}
    ):
        raise InvalidGitHubURLError("Invalid GitHub repository name.")

    return GitHubRepository(
        owner=owner,
        name=repository,
        canonical_url=f"https://github.com/{owner}/{repository}",
    )


def fetch_repository_metadata(
    repository: GitHubRepository,
    *,
    timeout_seconds: float = 15,
) -> GitHubRepositoryMetadata:
    """
    Fetch metadata for a public GitHub repository.

    Redirects are not followed. If a repository has moved or been renamed,
    the caller should supply its current URL.

    GitHub's `size` is an approximate repository size in KB. It is useful
    for an initial check but is not a hard limit on clone disk usage.
    """
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be greater than zero.")

    api_url = (
        f"https://api.github.com/repos/"
        f"{repository.owner}/{repository.name}"
    )

    try:
        response = requests.get(
            api_url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "multi-agent-ai-engineer",
            },
            timeout=timeout_seconds,
            allow_redirects=False,
        )
    except requests.Timeout as exc:
        raise GitHubAPIError(
            "The GitHub API request timed out."
        ) from exc
    except requests.RequestException as exc:
        raise GitHubAPIError(
            "Could not connect to the GitHub API."
        ) from exc

    if response.status_code in {301, 302, 307, 308}:
        raise GitHubAPIError(
            "GitHub redirected this repository. "
            "Use its current GitHub URL."
        )

    if response.status_code == 404:
        raise GitHubAPIError(
            "Repository not found or not publicly accessible."
        )

    if response.status_code in {403, 429}:
        raise GitHubAPIError(
            "GitHub denied the request or the API rate limit was reached."
        )

    if response.status_code != 200:
        raise GitHubAPIError(
            f"GitHub API returned HTTP {response.status_code}."
        )

    try:
        body = response.json()
    except ValueError as exc:
        raise GitHubAPIError(
            "GitHub returned an invalid JSON response."
        ) from exc

    if not isinstance(body, dict):
        raise GitHubAPIError(
            "GitHub returned an unexpected metadata response."
        )

    if body.get("private") is not False:
        raise GitHubAPIError(
            "Only public repositories are supported."
        )

    size_kb = body.get("size")
    default_branch = body.get("default_branch")
    description = body.get("description")

    # bool is a subclass of int in Python, so reject it explicitly.
    if (
        isinstance(size_kb, bool)
        or not isinstance(size_kb, int)
        or size_kb < 0
    ):
        raise GitHubAPIError(
            "GitHub returned an invalid repository size."
        )

    if not isinstance(default_branch, str) or not default_branch.strip():
        raise GitHubAPIError(
            "GitHub did not return a valid default branch."
        )

    if description is not None and not isinstance(description, str):
        raise GitHubAPIError(
            "GitHub returned an invalid repository description."
        )

    return GitHubRepositoryMetadata(
        owner=repository.owner,
        name=repository.name,
        canonical_url=repository.canonical_url,
        default_branch=default_branch,
        size_kb=size_kb,
        description=description,
    )
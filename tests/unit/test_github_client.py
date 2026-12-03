import pytest
import requests

from backend.repository.github_client import (
    GitHubAPIError,
    GitHubRepository,
    InvalidGitHubURLError,
    fetch_repository_metadata,
    parse_github_url,
)


class FakeResponse:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://github.com/example/project",
            GitHubRepository(
                owner="example",
                name="project",
                canonical_url="https://github.com/example/project",
            ),
        ),
        (
            "https://github.com/example/project.git",
            GitHubRepository(
                owner="example",
                name="project",
                canonical_url="https://github.com/example/project",
            ),
        ),
        (
            "https://github.com/example/project/",
            GitHubRepository(
                owner="example",
                name="project",
                canonical_url="https://github.com/example/project",
            ),
        ),
        (
            "  https://github.com/example/my.project  ",
            GitHubRepository(
                owner="example",
                name="my.project",
                canonical_url="https://github.com/example/my.project",
            ),
        ),
    ],
)
def test_valid_urls(url, expected):
    assert parse_github_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "github.com/example/project",
        "http://github.com/example/project",
        "https://example.com/example/project",
        "https://github.com.evil.example/example/project",
        "https://user:password@github.com/example/project",
        "https://github.com:443/example/project",
        "https://github.com/example",
        "https://github.com/example/project/issues",
        "https://github.com/example/project?tab=readme",
        "https://github.com/example/project#readme",
        "https://github.com/example/..",
        "https://github.com/example/project%2Fother",
        "https://github.com/example/my\\project",
        "https://github.com/bad--owner/project",
    ],
)
def test_invalid_urls_are_rejected(url):
    with pytest.raises(InvalidGitHubURLError):
        parse_github_url(url)


def test_fetch_public_repository_metadata(monkeypatch):
    repository = parse_github_url(
        "https://github.com/example/project"
    )

    def fake_get(url, **kwargs):
        assert url == "https://api.github.com/repos/example/project"
        assert kwargs["allow_redirects"] is False
        assert kwargs["timeout"] == 10

        return FakeResponse(
            200,
            {
                "private": False,
                "size": 512,
                "default_branch": "main",
                "description": "Example project",
            },
        )

    monkeypatch.setattr(requests, "get", fake_get)

    metadata = fetch_repository_metadata(
        repository,
        timeout_seconds=10,
    )

    assert metadata.owner == "example"
    assert metadata.name == "project"
    assert metadata.size_kb == 512
    assert metadata.default_branch == "main"
    assert metadata.description == "Example project"


@pytest.mark.parametrize("status_code", [301, 403, 404, 429, 500])
def test_api_errors_are_reported(monkeypatch, status_code):
    repository = parse_github_url(
        "https://github.com/example/project"
    )

    monkeypatch.setattr(
        requests,
        "get",
        lambda *args, **kwargs: FakeResponse(status_code),
    )

    with pytest.raises(GitHubAPIError):
        fetch_repository_metadata(repository)


def test_private_repository_is_rejected(monkeypatch):
    repository = parse_github_url(
        "https://github.com/example/project"
    )

    monkeypatch.setattr(
        requests,
        "get",
        lambda *args, **kwargs: FakeResponse(
            200,
            {
                "private": True,
                "size": 10,
                "default_branch": "main",
                "description": None,
            },
        ),
    )

    with pytest.raises(GitHubAPIError, match="public"):
        fetch_repository_metadata(repository)


def test_timeout_is_reported(monkeypatch):
    repository = parse_github_url(
        "https://github.com/example/project"
    )

    def fake_get(*args, **kwargs):
        raise requests.Timeout()

    monkeypatch.setattr(requests, "get", fake_get)

    with pytest.raises(GitHubAPIError, match="timed out"):
        fetch_repository_metadata(repository)


def test_invalid_metadata_is_rejected(monkeypatch):
    repository = parse_github_url(
        "https://github.com/example/project"
    )

    monkeypatch.setattr(
        requests,
        "get",
        lambda *args, **kwargs: FakeResponse(
            200,
            {
                "private": False,
                "size": "not-a-number",
                "default_branch": "main",
                "description": None,
            },
        ),
    )

    with pytest.raises(GitHubAPIError, match="size"):
        fetch_repository_metadata(repository)
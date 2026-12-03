from pathlib import Path

import pytest

from backend.repository.file_filter import check_entry


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    root.mkdir()
    return root


def test_allows_source_and_project_metadata(repository: Path):
    filenames = [
        "main.py",
        "README.md",
        "requirements.txt",
        "package.json",
        "package-lock.json",
        ".env.example",
    ]

    for filename in filenames:
        path = repository / filename
        path.write_bytes(b"example content\n")

        result = check_entry(repository, path)

        assert result.allowed, f"{filename}: {result.reason}"


@pytest.mark.parametrize(
    "directory_name",
    [
        ".git",
        "node_modules",
        "venv",
        ".venv",
        "__pycache__",
        "dist",
        "build",
        ".next",
    ],
)
def test_excludes_directories(
    repository: Path,
    directory_name: str,
):
    directory = repository / directory_name
    directory.mkdir()

    result = check_entry(repository, directory)

    assert not result.allowed
    assert result.reason == "excluded_directory"


def test_excludes_file_inside_ignored_directory(repository: Path):
    directory = repository / "node_modules"
    directory.mkdir()

    file_path = directory / "example.js"
    file_path.write_bytes(b"console.log('hello');\n")

    result = check_entry(repository, file_path)

    assert not result.allowed
    assert result.reason == "excluded_directory"


@pytest.mark.parametrize(
    "filename",
    [
        ".env",
        ".env.local",
        ".env.production",
        ".netrc",
        "id_rsa",
        "credentials.json",
        "private.pem",
        "private.key",
    ],
)
def test_excludes_secret_like_filenames(
    repository: Path,
    filename: str,
):
    file_path = repository / filename
    file_path.write_bytes(b"example\n")

    result = check_entry(repository, file_path)

    assert not result.allowed
    assert result.reason == "excluded_filename"


def test_excludes_binary_file(repository: Path):
    file_path = repository / "image.bin"
    file_path.write_bytes(b"\x00\x01\x02")

    result = check_entry(repository, file_path)

    assert not result.allowed
    assert result.reason == "binary_file"


def test_excludes_non_utf8_file(repository: Path):
    file_path = repository / "non_utf8.txt"
    file_path.write_bytes(b"\xff\xfe")

    result = check_entry(repository, file_path)

    assert not result.allowed
    assert result.reason == "not_utf8"


def test_excludes_oversized_file(repository: Path):
    file_path = repository / "large.txt"
    file_path.write_bytes(b"12345")

    result = check_entry(
        repository,
        file_path,
        max_file_size_bytes=4,
    )

    assert not result.allowed
    assert result.reason == "file_too_large"


def test_file_at_size_limit_is_allowed(repository: Path):
    file_path = repository / "small.txt"
    file_path.write_bytes(b"1234")

    result = check_entry(
        repository,
        file_path,
        max_file_size_bytes=4,
    )

    assert result.allowed


def test_rejects_path_outside_repository(
    repository: Path,
    tmp_path: Path,
):
    outside_file = tmp_path / "outside.txt"
    outside_file.write_bytes(b"outside\n")

    result = check_entry(repository, outside_file)

    assert not result.allowed
    assert result.reason == "outside_repository"


def test_rejects_symlink_when_supported(
    repository: Path,
    tmp_path: Path,
):
    outside_file = tmp_path / "outside.txt"
    outside_file.write_bytes(b"outside\n")

    link = repository / "link.txt"

    try:
        link.symlink_to(outside_file)
    except (OSError, NotImplementedError):
        pytest.skip(
            "Creating symlinks is not available for this Windows account."
        )

    result = check_entry(repository, link)

    assert not result.allowed
    assert result.reason == "symlink"


def test_missing_file_is_rejected(repository: Path):
    result = check_entry(repository, repository / "missing.txt")

    assert not result.allowed
    assert result.reason == "unreadable_or_missing"


def test_invalid_size_limit_raises_error(repository: Path):
    with pytest.raises(ValueError, match="greater than zero"):
        check_entry(
            repository,
            repository / "anything.txt",
            max_file_size_bytes=0,
        )
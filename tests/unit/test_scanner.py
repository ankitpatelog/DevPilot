import hashlib
from pathlib import Path

import pytest

from backend.repository.scanner import (
    RepositoryScanError,
    scan_repository,
)


def write_bytes(root: Path, relative_path: str, content: bytes) -> Path:
    """Write a test file without platform-specific newline conversion."""
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    root.mkdir()
    return root


def test_scans_tree_and_file_metadata(repository: Path):
    content = b"print('hello')\n"

    write_bytes(repository, "README.md", b"# Example\n")
    write_bytes(repository, "src/main.py", content)

    result = scan_repository(repository)

    assert result["total_files"] == 2

    records = {
        record["path"]: record
        for record in result["files"]
    }

    assert set(records) == {"README.md", "src/main.py"}
    assert records["src/main.py"]["extension"] == ".py"
    assert records["src/main.py"]["size_bytes"] == len(content)
    assert records["src/main.py"]["hash"] == hashlib.sha256(
        content
    ).hexdigest()

    tree = result["tree"]

    assert tree["type"] == "directory"
    assert tree["path"] == ""

    children = {
        child["name"]: child
        for child in tree["children"]
    }

    assert children["README.md"]["type"] == "file"
    assert children["src"]["type"] == "directory"

    source_children = children["src"]["children"]

    assert source_children == [
        {
            "name": "main.py",
            "path": "src/main.py",
            "type": "file",
        }
    ]


def test_excludes_filtered_files_and_directories(repository: Path):
    write_bytes(repository, "main.py", b"pass\n")
    write_bytes(repository, ".env", b"SECRET=value\n")
    write_bytes(
        repository,
        "node_modules/package/index.js",
        b"console.log('ignored');\n",
    )
    write_bytes(repository, "image.bin", b"\x00\x01")

    result = scan_repository(repository)

    assert [item["path"] for item in result["files"]] == ["main.py"]

    skipped = {
        item["path"]: item["reason"]
        for item in result["skipped"]
    }

    assert skipped[".env"] == "excluded_filename"
    assert skipped["node_modules"] == "excluded_directory"
    assert skipped["image.bin"] == "binary_file"

    # The scanner prunes node_modules rather than visiting its contents.
    assert "node_modules/package/index.js" not in skipped


def test_empty_repository(repository: Path):
    result = scan_repository(repository)

    assert result["total_files"] == 0
    assert result["files"] == []
    assert result["tree"]["children"] == []
    assert result["skipped"] == []


def test_excludes_oversized_file(repository: Path):
    write_bytes(repository, "large.txt", b"12345")

    result = scan_repository(
        repository,
        max_file_size_bytes=4,
    )

    assert result["total_files"] == 0
    assert result["skipped"] == [
        {
            "path": "large.txt",
            "reason": "file_too_large",
        }
    ]


def test_empty_directories_appear_in_tree(repository: Path):
    (repository / "empty").mkdir()

    result = scan_repository(repository)

    assert result["tree"]["children"] == [
        {
            "name": "empty",
            "path": "empty",
            "type": "directory",
            "children": [],
        }
    ]


def test_missing_root_raises_error(tmp_path: Path):
    with pytest.raises(
        RepositoryScanError,
        match="existing, non-symlink directory",
    ):
        scan_repository(tmp_path / "missing")


def test_invalid_size_limit_raises_error(repository: Path):
    with pytest.raises(ValueError, match="greater than zero"):
        scan_repository(
            repository,
            max_file_size_bytes=0,
        )


def test_symlink_is_not_scanned_when_supported(
    repository: Path,
    tmp_path: Path,
):
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"outside\n")

    link = repository / "link.txt"

    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip(
            "Creating symlinks is not available for this Windows account."
        )

    result = scan_repository(repository)

    assert result["files"] == []
    assert result["skipped"] == [
        {
            "path": "link.txt",
            "reason": "symlink",
        }
    ]
import sqlite3
from pathlib import Path

import pytest

from backend.context.retriever import retrieve_context_candidates
from backend.repository.indexer import index_repository
from backend.repository.scanner import scan_repository


def write_file(root: Path, relative_path: str, content: bytes) -> None:
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


@pytest.fixture
def indexed_repository(tmp_path: Path):
    root = tmp_path / "repository"
    root.mkdir()

    write_file(
        root,
        "service.py",
        b"import gateway\n"
        b"\n"
        b"def process_payment():\n"
        b"    return gateway.charge()\n",
    )
    write_file(
        root,
        "gateway.py",
        b"def charge():\n"
        b"    return True\n",
    )
    write_file(
        root,
        "tests/test_service.py",
        b"def test_service():\n"
        b"    assert True\n",
    )
    write_file(
        root,
        "README.md",
        b"# Project documentation\n",
    )

    connection = sqlite3.connect(":memory:")
    scan = scan_repository(root)

    index_repository(
        connection,
        repository_id="repo-1",
        repository_root=root,
        commit_sha="a" * 40,
        scanned_files=scan["files"],
    )

    yield connection

    connection.close()


def test_adds_dependency_test_and_documentation(indexed_repository):
    result = retrieve_context_candidates(
        indexed_repository,
        repository_id="repo-1",
        query="",
        target_file="service.py",
    )

    files = {item["path"]: item for item in result["files"]}

    assert "service.py" in files
    assert "gateway.py" in files
    assert "tests/test_service.py" in files
    assert "README.md" in files

    assert "explicit_target" in files["service.py"]["reasons"]
    assert "dependency_of:service.py" in files["gateway.py"]["reasons"]
    assert (
        "possible_test_for:service.py"
        in files["tests/test_service.py"]["reasons"]
    )
    assert "project_documentation" in files["README.md"]["reasons"]


def test_adds_direct_importer(indexed_repository):
    result = retrieve_context_candidates(
        indexed_repository,
        repository_id="repo-1",
        query="",
        target_file="gateway.py",
    )

    files = {item["path"]: item for item in result["files"]}

    assert "service.py" in files
    assert "imports:gateway.py" in files["service.py"]["reasons"]


def test_skips_graph_when_over_limit(indexed_repository):
    result = retrieve_context_candidates(
        indexed_repository,
        repository_id="repo-1",
        query="",
        target_file="service.py",
        max_graph_files=1,
    )

    assert any(
        "Dependency expansion was skipped" in warning
        for warning in result["warnings"]
    )


def test_results_are_scoped_to_repository(indexed_repository):
    result = retrieve_context_candidates(
        indexed_repository,
        repository_id="another-repo",
        query="",
        target_file="service.py",
    )

    assert result["files"] == []


def test_limit_is_respected(indexed_repository):
    result = retrieve_context_candidates(
        indexed_repository,
        repository_id="repo-1",
        query="",
        target_file="service.py",
        limit=1,
    )

    assert len(result["files"]) == 1
    assert result["files"][0]["path"] == "service.py"


def test_invalid_graph_limit_is_rejected(indexed_repository):
    with pytest.raises(ValueError, match="max_graph_files"):
        retrieve_context_candidates(
            indexed_repository,
            repository_id="repo-1",
            query="payment",
            max_graph_files=0,
        )
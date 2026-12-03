from pathlib import Path

import pytest

from backend.repository.project_detector import detect_project
from backend.repository.report import build_architecture_report
from backend.repository.scanner import scan_repository


def write_file(root: Path, relative_path: str, content: bytes) -> None:
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_builds_report_from_detector_and_scanner(tmp_path: Path):
    repository = tmp_path / "repository"
    repository.mkdir()

    write_file(
        repository,
        "requirements.txt",
        b"fastapi>=0.115\npytest>=8\n",
    )
    write_file(
        repository,
        "backend/main.py",
        b"print('hello')\n",
    )

    scan = scan_repository(repository)
    metadata = detect_project(repository)

    report = build_architecture_report(
        repository_id="repo-001",
        commit_sha="a" * 40,
        project_metadata=metadata,
        scanned_files=scan["files"],
    )

    assert report["repository_id"] == "repo-001"
    assert report["commit_sha"] == "a" * 40
    assert report["total_files"] == 2

    assert report["languages"] == [
        {
            "name": "Python",
            "evidence": ["backend/main.py"],
        }
    ]

    assert report["frameworks"] == [
        {
            "name": "FastAPI",
            "evidence": ["requirements.txt"],
        }
    ]

    assert report["test_frameworks"] == [
        {
            "name": "pytest",
            "evidence": ["requirements.txt"],
        }
    ]

    assert report["entry_points"] == ["backend/main.py"]


def test_omits_detection_without_evidence():
    report = build_architecture_report(
        repository_id="repo-001",
        commit_sha="a" * 40,
        project_metadata={
            "frameworks": ["FastAPI"],
            "evidence": {},
        },
        scanned_files=[
            {"path": "requirements.txt"},
        ],
    )

    assert report["frameworks"] == []


def test_omits_evidence_not_in_scanned_files():
    report = build_architecture_report(
        repository_id="repo-001",
        commit_sha="a" * 40,
        project_metadata={
            "frameworks": ["FastAPI"],
            "evidence": {
                "framework:FastAPI": ["excluded/requirements.txt"],
            },
        },
        scanned_files=[
            {"path": "README.md"},
        ],
    )

    assert report["frameworks"] == []


def test_omits_entry_point_not_in_scanned_files():
    report = build_architecture_report(
        repository_id="repo-001",
        commit_sha="a" * 40,
        project_metadata={
            "entry_points": ["main.py", "excluded/app.py"],
        },
        scanned_files=[
            {"path": "main.py"},
        ],
    )

    assert report["entry_points"] == ["main.py"]


def test_deduplicates_and_sorts_evidence():
    report = build_architecture_report(
        repository_id="repo-001",
        commit_sha="a" * 40,
        project_metadata={
            "languages": ["Python", "Python"],
            "evidence": {
                "language:Python": [
                    "z.py",
                    "a.py",
                    "a.py",
                ],
            },
        },
        scanned_files=[
            {"path": "z.py"},
            {"path": "a.py"},
            {"path": "a.py"},
        ],
    )

    assert report["total_files"] == 2
    assert report["languages"] == [
        {
            "name": "Python",
            "evidence": ["a.py", "z.py"],
        }
    ]


def test_empty_metadata_produces_empty_categories():
    report = build_architecture_report(
        repository_id="repo-001",
        commit_sha="a" * 40,
        project_metadata={},
        scanned_files=[],
    )

    assert report["total_files"] == 0
    assert report["languages"] == []
    assert report["frameworks"] == []
    assert report["entry_points"] == []


def test_rejects_empty_repository_id():
    with pytest.raises(ValueError, match="repository_id"):
        build_architecture_report(
            repository_id="",
            commit_sha="a" * 40,
            project_metadata={},
            scanned_files=[],
        )
from __future__ import annotations

from typing import Any


# Each output category is paired with the evidence prefix produced by
# project_detector.py.
EVIDENCE_CATEGORIES = {
    "languages": "language",
    "frameworks": "framework",
    "package_managers": "package_manager",
    "test_frameworks": "test_framework",
    "build_tools": "build_tool",
}


def build_architecture_report(
    *,
    repository_id: str,
    commit_sha: str,
    project_metadata: dict[str, Any],
    scanned_files: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Build a deterministic report from detector and scanner output.

    A technology is included only when the detector supplies at least one
    evidence path present in the scanner's accepted file list.

    Entry points are candidate paths supplied by the detector and must also
    exist in the scanner's accepted file list.

    The commit SHA identifies the report's declared repository revision.
    This function does not independently verify Git HEAD.
    """
    if not repository_id.strip():
        raise ValueError("repository_id cannot be empty.")

    if not commit_sha.strip():
        raise ValueError("commit_sha cannot be empty.")

    accepted_paths = {
        record["path"]
        for record in scanned_files
        if isinstance(record, dict)
        and isinstance(record.get("path"), str)
        and record["path"]
    }

    raw_evidence = project_metadata.get("evidence", {})

    if not isinstance(raw_evidence, dict):
        raw_evidence = {}

    report: dict[str, Any] = {
        "repository_id": repository_id,
        "commit_sha": commit_sha,
        "total_files": len(accepted_paths),
        "entry_points": [],
    }

    for category, prefix in EVIDENCE_CATEGORIES.items():
        values = project_metadata.get(category, [])

        if not isinstance(values, list):
            values = []

        findings: list[dict[str, Any]] = []
        seen: set[str] = set()

        for value in values:
            if not isinstance(value, str) or not value or value in seen:
                continue

            evidence_key = f"{prefix}:{value}"
            paths = raw_evidence.get(evidence_key, [])

            if not isinstance(paths, list):
                continue

            # Do not include evidence for files the scanner did not accept.
            valid_paths = sorted(
                {
                    path
                    for path in paths
                    if isinstance(path, str) and path in accepted_paths
                }
            )

            if not valid_paths:
                continue

            seen.add(value)
            findings.append(
                {
                    "name": value,
                    "evidence": valid_paths,
                }
            )

        report[category] = sorted(
            findings,
            key=lambda finding: finding["name"].casefold(),
        )

    entry_points = project_metadata.get("entry_points", [])

    if isinstance(entry_points, list):
        report["entry_points"] = sorted(
            {
                path
                for path in entry_points
                if isinstance(path, str) and path in accepted_paths
            }
        )

    return report
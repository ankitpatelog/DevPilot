from __future__ import annotations

import re
import sqlite3
from pathlib import PurePosixPath
from typing import Any
from backend.repository.dependency_graph import build_dependency_graph
from backend.repository.parser import parse_source

from backend.repository.indexer import search_code, search_symbols


# Common words usually add noise to short code-search queries.
# This is deliberately a small list; retrieval remains approximate.
STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "for",
        "in",
        "is",
        "of",
        "on",
        "the",
        "to",
        "with",
    }
)


def _query_terms(query: str) -> list[str]:
    """
    Extract distinct search terms in their original order.

    The existing FTS search accepts at most 20 terms. We use at most
    five here to keep individual lookups bounded.
    """
    terms: list[str] = []
    seen: set[str] = set()

    for term in re.findall(r"\w+", query, flags=re.UNICODE):
        normalized = term.casefold()

        if normalized in STOP_WORDS or normalized in seen:
            continue

        seen.add(normalized)
        terms.append(term)

        if len(terms) == 5:
            break

    return terms


def retrieve_relevant_files(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    query: str,
    target_file: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    Return ranked indexed files relevant to a task.

    Ranking signals:
      - Explicit target path: highest priority.
      - Exact filename appearing in the query.
      - Symbol-name match.
      - Individual keyword match in indexed content.

    Results contain paths and reasons, not file contents.

    The caller must ensure that the repository has a current index before
    calling this function. An explicit target is included only if that
    exact path exists in the repository's index.
    """
    if not repository_id.strip():
        raise ValueError("repository_id cannot be empty.")

    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100.")

    query = query.strip()

    if not query and not target_file:
        return []

    # Bound intermediate results separately from the final result count.
    lookup_limit = min(max(limit * 5, 20), 100)

    # Each path gets a deterministic score and a set of explanations.
    candidates: dict[str, dict[str, Any]] = {}

    def add_candidate(path: str, score: int, reason: str) -> None:
        candidate = candidates.setdefault(
            path,
            {
                "path": path,
                "score": 0,
                "reasons": set(),
            },
        )

        # A reason contributes at most once per file.
        if reason not in candidate["reasons"]:
            candidate["score"] += score
            candidate["reasons"].add(reason)

    if target_file:
        row = connection.execute(
            """
            SELECT path
            FROM code_index_files
            WHERE repository_id = ? AND path = ?
            """,
            (repository_id, target_file),
        ).fetchone()

        if row is not None:
            add_candidate(row[0], 100, "explicit_target")

    # Compare complete filenames against the query without interpreting
    # query text as SQL or as a filesystem path.
    if query:
        rows = connection.execute(
            """
            SELECT path
            FROM code_index_files
            WHERE repository_id = ?
            ORDER BY path
            """,
            (repository_id,),
        ).fetchall()

        query_folded = query.casefold()

        for row in rows:
            path = row[0]
            filename = PurePosixPath(path).name

            if filename and filename.casefold() in query_folded:
                add_candidate(path, 40, "filename_match")

    terms = _query_terms(query)

    for term in terms:
        symbol_results = search_symbols(
            connection,
            repository_id=repository_id,
            query=term,
            limit=lookup_limit,
        )

        for symbol in symbol_results:
            add_candidate(
                symbol["file_path"],
                20,
                f"symbol_match:{term.casefold()}",
            )

        code_results = search_code(
            connection,
            repository_id=repository_id,
            query=term,
            limit=lookup_limit,
        )

        for result in code_results:
            add_candidate(
                result["path"],
                5,
                f"keyword_match:{term.casefold()}",
            )

    ranked = sorted(
        candidates.values(),
        key=lambda item: (-item["score"], item["path"]),
    )

    return [
        {
            "path": item["path"],
            "score": item["score"],
            "reasons": sorted(item["reasons"]),
        }
        for item in ranked[:limit]
    ]
    

def retrieve_context_candidates(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    query: str,
    target_file: str | None = None,
    limit: int = 20,
    max_graph_files: int = 500,
) -> dict[str, Any]:
    """
    Retrieve candidate files and related context from the existing index.

    The caller is responsible for checking that the index exists and is
    current for the repository's recorded commit.

    Graph expansion is skipped when the indexed repository exceeds
    max_graph_files. This avoids unexpectedly parsing an unlimited number
    of files during one retrieval request.
    """
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100.")

    if max_graph_files < 1:
        raise ValueError("max_graph_files must be greater than zero.")

    initial = retrieve_relevant_files(
        connection,
        repository_id=repository_id,
        query=query,
        target_file=target_file,
        limit=min(limit, 10),
    )

    # Keep the initial ordering and scores supplied by the basic retriever.
    candidates: dict[str, dict[str, Any]] = {
        item["path"]: {
            "path": item["path"],
            "score": item["score"],
            "reasons": set(item["reasons"]),
        }
        for item in initial
    }

    def add_candidate(path: str, score: int, reason: str) -> None:
        item = candidates.setdefault(
            path,
            {"path": path, "score": 0, "reasons": set()},
        )

        if reason not in item["reasons"]:
            item["score"] += score
            item["reasons"].add(reason)

    rows = connection.execute(
        """
        SELECT path
        FROM code_index_files
        WHERE repository_id = ?
        ORDER BY path
        """,
        (repository_id,),
    ).fetchall()

    indexed_paths = {row[0] for row in rows}
    warnings: list[str] = []

    # Expand only from the initially retrieved source files. We do not
    # recursively expand newly added files.
    seed_paths = [
        item["path"]
        for item in initial
        if item["path"] in indexed_paths
    ]

    if len(indexed_paths) <= max_graph_files:
        content_rows = connection.execute(
            """
            SELECT path, content
            FROM code_index_fts
            WHERE repository_id = ?
            ORDER BY path
            """,
            (repository_id,),
        ).fetchall()

        parsed_files = [
            parse_source(row[0], row[1])
            for row in content_rows
        ]

        graph = build_dependency_graph(parsed_files)

        for seed in seed_paths:
            for path in graph.dependencies_of(seed):
                add_candidate(path, 10, f"dependency_of:{seed}")

            for path in graph.importers_of(seed):
                add_candidate(path, 8, f"imports:{seed}")

        parse_issue_count = sum(
            result["status"] in {"error", "partial"}
            for result in parsed_files
        )

        if parse_issue_count:
            warnings.append(
                f"{parse_issue_count} file(s) could not be parsed completely; "
                "dependency results may be incomplete."
            )

        if graph.unresolved_imports:
            warnings.append(
                f"{len(graph.unresolved_imports)} import(s) could not be "
                "resolved; dependency results may be incomplete."
            )
    else:
        warnings.append(
            "Dependency expansion was skipped because the repository "
            f"contains more than {max_graph_files} indexed files."
        )

    # Test matching uses common filename conventions. It is not proof that
    # the test covers a particular source file.
    test_paths = [
        path
        for path in indexed_paths
        if _is_likely_test(path)
    ]

    for seed in seed_paths:
        if _is_likely_test(seed):
            continue

        source_stem = PurePosixPath(seed).stem.casefold()

        for test_path in test_paths:
            test_name = PurePosixPath(test_path).name.casefold()

            if _test_name_matches(test_name, source_stem):
                add_candidate(test_path, 12, f"possible_test_for:{seed}")

    # Include only a small, deterministic set of common documentation files.
    # Instruction scoping is handled separately by the instruction loader.
    documentation_names = {"readme.md", "contributing.md"}

    documentation_paths = sorted(
        path
        for path in indexed_paths
        if PurePosixPath(path).name.casefold() in documentation_names
    )

    for path in documentation_paths[:3]:
        add_candidate(path, 2, "project_documentation")

    ranked = sorted(
        candidates.values(),
        key=lambda item: (-item["score"], item["path"]),
    )

    return {
        "files": [
            {
                "path": item["path"],
                "score": item["score"],
                "reasons": sorted(item["reasons"]),
            }
            for item in ranked[:limit]
        ],
        "warnings": warnings,
    }


def _is_likely_test(path: str) -> bool:
    """Recognize a few common Python and JavaScript test conventions."""
    name = PurePosixPath(path).name.casefold()

    return (
        (name.startswith("test_") and name.endswith(".py"))
        or name.endswith("_test.py")
        or any(
            name.endswith(suffix)
            for suffix in (
                ".test.js",
                ".test.jsx",
                ".test.ts",
                ".test.tsx",
                ".spec.js",
                ".spec.jsx",
                ".spec.ts",
                ".spec.tsx",
            )
        )
    )


def _test_name_matches(test_name: str, source_stem: str) -> bool:
    """Match a source stem against supported test filename conventions."""
    if not source_stem:
        return False

    expected_names = {
        f"test_{source_stem}.py",
        f"{source_stem}_test.py",
    }

    for extension in ("js", "jsx", "ts", "tsx"):
        expected_names.add(f"{source_stem}.test.{extension}")
        expected_names.add(f"{source_stem}.spec.{extension}")

    return test_name in expected_names
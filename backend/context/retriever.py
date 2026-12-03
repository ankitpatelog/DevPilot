from __future__ import annotations

import re
import sqlite3
from pathlib import PurePosixPath
from typing import Any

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
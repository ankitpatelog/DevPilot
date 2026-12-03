from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


SymbolType = Literal["class", "function", "method"]


@dataclass(frozen=True)
class Symbol:
    """A source-code definition extracted from one file."""

    file_path: str
    language: str
    name: str
    qualified_name: str
    symbol_type: SymbolType
    line: int
    end_line: int
    class_name: str | None = None
    is_async: bool | None = None


def extract_symbols(parsed_file: dict[str, Any]) -> list[Symbol]:
    """
    Convert one parser result into symbol records.

    Files with status "ok" or "partial" can produce symbols. Files with
    status "error" or "unsupported" produce an empty list.

    Invalid definition records are skipped rather than creating incomplete
    index entries. The parser result remains available to the caller for
    inspecting parsing errors.
    """
    if parsed_file.get("status") not in {"ok", "partial"}:
        return []

    file_path = parsed_file.get("file")
    language = parsed_file.get("language")

    if not isinstance(file_path, str) or not file_path:
        return []

    if not isinstance(language, str) or not language:
        return []

    symbols: list[Symbol] = []

    groups: tuple[tuple[str, SymbolType], ...] = (
        ("classes", "class"),
        ("functions", "function"),
        ("methods", "method"),
    )

    for field_name, symbol_type in groups:
        records = parsed_file.get(field_name, [])

        if not isinstance(records, list):
            continue

        for record in records:
            if not isinstance(record, dict):
                continue

            name = record.get("name")
            qualified_name = record.get("qualified_name")
            line = record.get("line")
            end_line = record.get("end_line")

            if not isinstance(name, str) or not name:
                continue

            if not isinstance(qualified_name, str) or not qualified_name:
                continue

            # bool is an int subclass, but is not a valid line number.
            if (
                isinstance(line, bool)
                or not isinstance(line, int)
                or line < 1
            ):
                continue

            if (
                isinstance(end_line, bool)
                or not isinstance(end_line, int)
                or end_line < line
            ):
                continue

            class_name = record.get("class_name")
            is_async = record.get("is_async")

            if not isinstance(class_name, str):
                class_name = None

            if not isinstance(is_async, bool):
                is_async = None

            symbols.append(
                Symbol(
                    file_path=file_path,
                    language=language,
                    name=name,
                    qualified_name=qualified_name,
                    symbol_type=symbol_type,
                    line=line,
                    end_line=end_line,
                    class_name=class_name,
                    is_async=is_async,
                )
            )

    # Return definitions in source order rather than grouped by type.
    return sorted(
        symbols,
        key=lambda symbol: (
            symbol.line,
            symbol.end_line,
            symbol.qualified_name,
        ),
    )
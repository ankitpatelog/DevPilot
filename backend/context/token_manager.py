from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import tiktoken


@dataclass(frozen=True)
class ContextSection:
    """
    A context item to include in a prompt.

    Lower priority numbers are included first. Labels should identify the
    source, for example: "Target file: backend/main.py".
    """

    label: str
    content: str
    priority: int


@dataclass(frozen=True)
class BudgetedContext:
    """The rendered context and the decisions made while budgeting."""

    text: str
    token_count: int
    included_labels: list[str]
    truncated_labels: list[str]
    omitted_labels: list[str]
    duplicate_labels: list[str]


class TokenManager:
    """Count and budget text using one configured tiktoken encoding."""

    def __init__(self, encoding_name: str = "cl100k_base") -> None:
        try:
            self._encoding = tiktoken.get_encoding(encoding_name)
        except ValueError as exc:
            raise ValueError(
                f"Unknown tiktoken encoding: {encoding_name}"
            ) from exc

    def count_tokens(self, text: str) -> int:
        """
        Count tokens without treating repository text as special tokens.

        Repository content is untrusted text and must not be interpreted
        as tokenizer control syntax.
        """
        return len(self._encoding.encode(text, disallowed_special=()))

    def _prefix_by_tokens(self, text: str, token_limit: int) -> str:
        """
        Return a valid UTF-8 prefix using at most token_limit tokens.

        A token boundary can split a UTF-8 character, so incomplete trailing
        bytes are discarded. Recounting ensures the returned text fits.
        """
        if token_limit <= 0:
            return ""

        tokens = self._encoding.encode(text, disallowed_special=())
        tokens = tokens[:token_limit]

        while tokens:
            raw = b"".join(
                self._encoding.decode_single_token_bytes(token)
                for token in tokens
            )
            prefix = raw.decode("utf-8", errors="ignore")

            if self.count_tokens(prefix) <= token_limit:
                return prefix

            tokens.pop()

        return ""

    @staticmethod
    def _render_section(label: str, content: str) -> str:
        return f"--- {label} ---\n{content}\n"

    def budget_sections(
        self,
        sections: Sequence[ContextSection],
        *,
        max_tokens: int,
    ) -> BudgetedContext:
        """
        Render sections in priority order within a total token budget.

        Exact duplicate content is included once. Token counts include
        section labels and separators. The returned text is a context pack,
        not a complete model request.
        """
        if max_tokens < 0:
            raise ValueError("max_tokens cannot be negative.")

        ordered = sorted(
            enumerate(sections),
            key=lambda item: (item[1].priority, item[0]),
        )

        rendered = ""
        included: list[str] = []
        truncated: list[str] = []
        omitted: list[str] = []
        duplicates: list[str] = []
        seen_content: set[str] = set()

        for _, section in ordered:
            if not section.label.strip() or not section.content:
                omitted.append(section.label)
                continue

            if section.content in seen_content:
                duplicates.append(section.label)
                continue

            seen_content.add(section.content)

            full_section = self._render_section(
                section.label,
                section.content,
            )

            if self.count_tokens(rendered + full_section) <= max_tokens:
                rendered += full_section
                included.append(section.label)
                continue

            # Reserve space for the label and separators first.
            empty_section = self._render_section(section.label, "")

            if self.count_tokens(rendered + empty_section) >= max_tokens:
                omitted.append(section.label)
                continue

            # Tokenization across concatenation boundaries can change the
            # count. Verify the complete rendered result before accepting it.
            content_limit = max_tokens - self.count_tokens(
                rendered + empty_section
            )

            prefix = self._prefix_by_tokens(section.content, content_limit)

            while prefix:
                candidate = rendered + self._render_section(
                    section.label,
                    prefix,
                )

                if self.count_tokens(candidate) <= max_tokens:
                    rendered = candidate
                    included.append(section.label)
                    truncated.append(section.label)
                    break

                content_limit -= 1
                prefix = self._prefix_by_tokens(
                    section.content,
                    content_limit,
                )

            if not prefix:
                omitted.append(section.label)

        return BudgetedContext(
            text=rendered,
            token_count=self.count_tokens(rendered),
            included_labels=included,
            truncated_labels=truncated,
            omitted_labels=omitted,
            duplicate_labels=duplicates,
        )
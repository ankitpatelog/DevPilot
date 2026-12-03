from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal


# These directories are skipped completely. The scanner should not recurse
# into them.
EXCLUDED_DIRECTORY_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        "dist",
        "build",
        ".next",
        ".nuxt",
        "coverage",
    }
)

# Exact filenames that commonly contain secrets.
EXCLUDED_FILE_NAMES = frozenset(
    {
        ".env",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "credentials.json",
        "service-account.json",
    }
)

# Common private-key and certificate bundle extensions.
# This is a conservative filename filter, not a secret scanner.
EXCLUDED_FILE_EXTENSIONS = frozenset(
    {
        ".pem",
        ".key",
        ".p12",
        ".pfx",
    }
)


@dataclass(frozen=True)
class FilterResult:
    """Decision returned by the repository filter."""

    allowed: bool
    reason: str


EntryType = Literal["file", "directory"]


def _excluded_name(name: str, entry_type: EntryType) -> bool:
    """Check whether a single path component is excluded."""
    lowered = name.lower()

    if entry_type == "directory":
        return lowered in EXCLUDED_DIRECTORY_NAMES

    if lowered in EXCLUDED_FILE_NAMES:
        return True

    # Keep .env.example and .env.sample as useful project documentation.
    # They must still be treated as untrusted content.
    if lowered in {".env.example", ".env.sample"}:
        return False

    if lowered.startswith(".env."):
        return True

    return Path(lowered).suffix in EXCLUDED_FILE_EXTENSIONS


def check_entry(
    repository_root: Path,
    entry_path: Path,
    *,
    max_file_size_bytes: int = 1_048_576,
) -> FilterResult:
    """
    Decide whether a repository entry can be scanned.

    `entry_path` must be an absolute path or a path relative to the current
    working directory, as returned by Path.iterdir() / os.walk(). The scanner
    should pass paths derived from repository_root.

    Files must be regular UTF-8 text files and fit within the size limit.
    Directories are checked without reading their contents.

    This implementation assumes the workspace is controlled by the local
    application. It is not race-resistant against a hostile process changing
    filesystem entries while scanning.
    """
    if max_file_size_bytes <= 0:
        raise ValueError("max_file_size_bytes must be greater than zero.")

    root = Path(repository_root).absolute()
    candidate = Path(entry_path).absolute()

    # Check the lexical path first so a symlink cannot hide the path used
    # to reach the entry.
    try:
        relative = candidate.relative_to(root)
    except ValueError:
        return FilterResult(False, "outside_repository")

    try:
        if root.is_symlink() or not root.is_dir():
            return FilterResult(False, "invalid_repository_root")

        # Reject symlinks at every level, including the final entry.
        current = root

        for part in relative.parts:
            current = current / part

            if current.is_symlink():
                return FilterResult(False, "symlink")

        resolved_root = root.resolve(strict=True)
        resolved_candidate = candidate.resolve(strict=True)

        if not resolved_candidate.is_relative_to(resolved_root):
            return FilterResult(False, "outside_repository")

        # Check every parent directory as well as the entry itself.
        # This prevents direct access to files inside excluded directories.
        for part in relative.parts[:-1]:
            if _excluded_name(part, "directory"):
                return FilterResult(False, "excluded_directory")

        if candidate.is_dir():
            if relative.parts and _excluded_name(candidate.name, "directory"):
                return FilterResult(False, "excluded_directory")

            return FilterResult(True, "allowed")

        if not candidate.is_file():
            return FilterResult(False, "not_regular_file")

        if _excluded_name(candidate.name, "file"):
            return FilterResult(False, "excluded_filename")

        if candidate.stat().st_size > max_file_size_bytes:
            return FilterResult(False, "file_too_large")

        # Read at most the configured limit plus one byte. The extra byte
        # detects files that grow after the size check.
        with candidate.open("rb") as file:
            content = file.read(max_file_size_bytes + 1)

        if len(content) > max_file_size_bytes:
            return FilterResult(False, "file_too_large")

        if b"\x00" in content:
            return FilterResult(False, "binary_file")

        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            return FilterResult(False, "not_utf8")

        return FilterResult(True, "allowed")

    except (OSError, RuntimeError):
        # Includes missing files, permission errors and symlink loops.
        return FilterResult(False, "unreadable_or_missing")
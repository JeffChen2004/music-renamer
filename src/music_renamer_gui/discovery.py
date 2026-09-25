"""Non-recursive candidate discovery; Core decides source safety."""

from __future__ import annotations

from pathlib import Path


SUPPORTED_SUFFIXES = frozenset({".opus", ".m4a"})


def discover_candidates(folder: Path) -> tuple[Path, ...]:
    """Return supported entries without following links or filtering by file type."""

    candidates = (
        entry for entry in folder.iterdir() if entry.suffix.lower() in SUPPORTED_SUFFIXES
    )
    return tuple(sorted(candidates, key=lambda entry: (entry.name.casefold(), entry.name)))

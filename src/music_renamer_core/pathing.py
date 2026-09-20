"""Stable Windows-first path comparison helpers."""

from __future__ import annotations

import os
from pathlib import Path


def absolute_path(path: str | Path) -> Path:
    """Return a normalized absolute path without resolving links."""

    return Path(os.path.abspath(os.fspath(path)))


def exact_path_key(path: Path) -> str:
    """Preserve spelling and case while normalizing path syntax."""

    return os.path.normpath(os.fspath(path))


def windows_path_key(path: Path) -> str:
    """Comparison key for the project's Windows-first collision semantics."""

    return exact_path_key(absolute_path(path)).casefold()


def find_windows_equivalent_entry(path: Path) -> Path | None:
    """Find an existing directory entry using case-insensitive name matching."""

    if os.path.lexists(path):
        return path
    parent = path.parent
    if not parent.is_dir():
        return None
    target_name = path.name.casefold()
    for entry in parent.iterdir():
        if entry.name.casefold() == target_name:
            return entry
    return None

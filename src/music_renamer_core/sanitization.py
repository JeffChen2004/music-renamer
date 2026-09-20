"""Windows-safe filename stem sanitization."""

from __future__ import annotations

import re


_INVALID_WINDOWS_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WINDOWS_STEMS = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


def sanitize_windows_stem(stem: str, replacement: str = "_") -> str:
    """Sanitize only the filename stem; callers retain the original suffix."""

    if not replacement or _INVALID_WINDOWS_CHARACTERS.search(replacement):
        raise ValueError("replacement must be a non-empty Windows-safe string")

    sanitized = _INVALID_WINDOWS_CHARACTERS.sub(replacement, stem).rstrip(" .")
    if not sanitized:
        raise ValueError("Filename is empty after Windows sanitization")

    # Windows reserves these device names even when an extension is present.
    if sanitized.split(".", 1)[0].upper() in _RESERVED_WINDOWS_STEMS:
        sanitized += "_"
    return sanitized


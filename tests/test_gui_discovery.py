from __future__ import annotations

from pathlib import Path

import pytest

from music_renamer_gui.discovery import discover_candidates


def test_discovery_is_nonrecursive_case_insensitive_and_stably_sorted(tmp_path: Path) -> None:
    for name in ("beta.m4a", "Alpha.OPUS", "delta.opus", "Gamma.M4A", "ignore.mp3"):
        (tmp_path / name).write_bytes(b"")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "hidden.opus").write_bytes(b"")

    assert [path.name for path in discover_candidates(tmp_path)] == [
        "Alpha.OPUS", "beta.m4a", "delta.opus", "Gamma.M4A"
    ]


def test_discovery_empty_and_unsupported_files(tmp_path: Path) -> None:
    assert discover_candidates(tmp_path) == ()
    (tmp_path / "notes.txt").write_text("ignored")
    assert discover_candidates(tmp_path) == ()


def test_discovery_does_not_hide_supported_non_regular_entry(tmp_path: Path) -> None:
    (tmp_path / "directory.opus").mkdir()
    assert discover_candidates(tmp_path) == (tmp_path / "directory.opus",)


def test_discovery_enumeration_failure(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        discover_candidates(tmp_path / "missing")

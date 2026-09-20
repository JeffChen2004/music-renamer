import os
from dataclasses import replace
import importlib
from pathlib import Path
from uuid import uuid4

import pytest

from music_renamer_core import (
    FileIdentityError,
    RenamePlan,
    RenamePlanner,
    TrackMetadata,
    preflight,
)


class Reader:
    def __init__(self, title: str = "target") -> None:
        self.title = title

    def read(self, path: str | Path) -> TrackMetadata:
        return TrackMetadata(title=self.title)


def _make_plan(source: Path, title: str = "target") -> RenamePlan:
    return RenamePlanner(template="{title}", reader=Reader(title)).plan([source])


def _codes(plan: RenamePlan) -> set[str]:
    return {issue.code for issue in preflight(plan).issues}


def test_valid_plan_passes_preflight(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")

    result = preflight(_make_plan(source))

    assert result.is_valid
    assert result.issues == ()


def test_source_missing_after_planning(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    plan = _make_plan(source)
    source.unlink()

    assert "source_missing" in _codes(plan)


def test_source_replaced_after_planning(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    plan = _make_plan(source)
    identity = plan.items[0].source_identity
    assert identity is not None
    if identity.file_id is None:
        pytest.skip("Platform does not expose a reliable file identity")
    original_mtime = identity.mtime_ns
    source.unlink()
    source.write_bytes(b"audio")
    os.utime(source, ns=(original_mtime, original_mtime))

    assert "source_replaced" in _codes(plan)


def test_source_size_change_after_planning(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    plan = _make_plan(source)
    source.write_bytes(b"audio changed")

    assert "source_size_changed" in _codes(plan)


def test_source_mtime_change_after_planning(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    plan = _make_plan(source)
    identity = plan.items[0].source_identity
    assert identity is not None
    changed = identity.mtime_ns + 2_000_000_000
    os.utime(source, ns=(changed, changed))

    assert "source_mtime_changed" in _codes(plan)


def test_destination_appeared_after_planning(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    plan = _make_plan(source)
    destination = plan.items[0].destination_path
    assert destination is not None
    destination.write_bytes(b"unrelated")

    assert "unrelated_destination_exists" in _codes(plan)


def test_destination_parent_missing(tmp_path: Path) -> None:
    directory = tmp_path / "music"
    directory.mkdir()
    source = directory / "source.opus"
    source.write_bytes(b"audio")
    plan = _make_plan(source)
    source.unlink()
    directory.rmdir()

    codes = _codes(plan)
    assert "source_missing" in codes
    assert "destination_parent_missing" in codes


def test_source_replaced_by_special_file(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    plan = _make_plan(source)
    source.unlink()
    source.mkdir()

    assert "source_not_regular" in _codes(plan)


def test_source_replaced_by_symlink_is_rejected(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    plan = _make_plan(source)

    preflight_module = importlib.import_module("music_renamer_core.preflight")

    def reject_link(path: str | Path):
        checked = Path(path)
        raise FileIdentityError(
            "source_symlink",
            f"Symbolic links are not supported: {checked}",
            checked,
        )

    monkeypatch.setattr(preflight_module, "capture_file_identity", reject_link)

    assert "source_symlink" in _codes(plan)


def test_preflight_rechecks_duplicate_source_and_destination(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    original = _make_plan(source).items[0]
    duplicate = replace(original, item_id=uuid4())
    tampered_plan = RenamePlan((original, duplicate))

    codes = _codes(tampered_plan)

    assert "duplicate_source" in codes
    assert "duplicate_destination" in codes


def test_cross_directory_destination_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")
    other = tmp_path / "other"
    other.mkdir()
    plan = _make_plan(source)
    item = plan.items[0]
    changed = replace(item, destination_path=other / "target.opus")

    assert "cross_directory_rename" in _codes(RenamePlan((changed,)))

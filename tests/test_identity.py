import os
from pathlib import Path

from music_renamer_core import (
    FileIdentitySnapshot,
    RenamePlanner,
    RenameStatus,
    TrackMetadata,
    capture_file_identity,
)
from music_renamer_core.identity import identities_match


class MutatingReader:
    def read(self, path: str | Path) -> TrackMetadata:
        Path(path).write_bytes(b"changed while reading")
        return TrackMetadata(title="Song", artist="Artist")


def test_identity_snapshot_is_created_for_regular_file(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"audio")

    snapshot = capture_file_identity(source)

    assert snapshot.size == 5
    assert snapshot.mtime_ns == source.stat().st_mtime_ns
    assert snapshot.device_id is not None


def test_identity_fallback_does_not_invent_platform_ids() -> None:
    first = FileIdentitySnapshot(None, None, 5, 123)
    same = FileIdentitySnapshot(None, None, 5, 123)
    changed = FileIdentitySnapshot(None, None, 6, 123)

    assert identities_match(first, same)
    assert not identities_match(first, changed)


def test_planner_detects_source_change_during_metadata_read(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"before")

    item = RenamePlanner(reader=MutatingReader()).plan([source]).items[0]

    assert item.status is RenameStatus.ERROR
    assert {issue.code for issue in item.issues} == {
        "source_changed_during_metadata_read"
    }


def test_duplicate_physical_identity_is_rejected(tmp_path: Path) -> None:
    first = tmp_path / "first.opus"
    second = tmp_path / "second.opus"
    first.write_bytes(b"same physical file")
    try:
        os.link(first, second)
    except OSError:
        import pytest

        pytest.skip("Hard links are unavailable on this filesystem")

    class Reader:
        def read(self, path: str | Path) -> TrackMetadata:
            return TrackMetadata(title=Path(path).stem + " target")

    plan = RenamePlanner(template="{title}", reader=Reader()).plan([first, second])

    assert all(item.status is RenameStatus.ERROR for item in plan.items)
    assert all(
        "duplicate_physical_source" in {issue.code for issue in item.issues}
        for item in plan.items
    )

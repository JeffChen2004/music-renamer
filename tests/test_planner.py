from pathlib import Path

from music_renamer_core import RenamePlanner, RenameStatus, TrackMetadata


class FakeReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def test_planner_preserves_extension_and_is_dry_run(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"not real audio")
    reader = FakeReader({source.name: TrackMetadata(title="Song", artist="Artist")})

    item = RenamePlanner(reader=reader).plan([source]).items[0]

    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / "Artist - Song.opus"
    assert source.exists()
    assert not item.destination_path.exists()


def test_duplicate_destination_marks_every_item_as_error(tmp_path: Path) -> None:
    first = tmp_path / "one.opus"
    second = tmp_path / "two.opus"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    metadata = TrackMetadata(title="Song", artist="Artist")
    reader = FakeReader({first.name: metadata, second.name: metadata})

    plan = RenamePlanner(reader=reader).plan([first, second])

    assert [item.status for item in plan.items] == [
        RenameStatus.ERROR,
        RenameStatus.ERROR,
    ]
    assert all("Duplicate destination" in item.errors[-1] for item in plan.items)


def test_existing_destination(tmp_path: Path) -> None:
    source = tmp_path / "source.m4a"
    destination = tmp_path / "Artist - Song.m4a"
    source.write_bytes(b"source")
    destination.write_bytes(b"existing")
    reader = FakeReader({source.name: TrackMetadata(title="Song", artist="Artist")})

    item = RenamePlanner(reader=reader).plan([source]).items[0]

    assert item.status is RenameStatus.ERROR
    assert item.errors == ("Destination file already exists",)


def test_unchanged_filename(tmp_path: Path) -> None:
    source = tmp_path / "Artist - Song.opus"
    source.write_bytes(b"not real audio")
    reader = FakeReader({source.name: TrackMetadata(title="Song", artist="Artist")})

    item = RenamePlanner(reader=reader).plan([source]).items[0]

    assert item.status is RenameStatus.UNCHANGED
    assert item.destination_path == source


def test_missing_required_metadata_is_an_error(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    reader = FakeReader({source.name: TrackMetadata(title="Song")})

    item = RenamePlanner(reader=reader).plan([source]).items[0]

    assert item.status is RenameStatus.ERROR
    assert item.destination_path is None
    assert item.errors == ("Missing metadata: artist",)


def test_sanitization_produces_warning(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    reader = FakeReader(
        {source.name: TrackMetadata(title="Song?", artist="Artist/Name")}
    )

    item = RenamePlanner(reader=reader).plan([source]).items[0]

    assert item.status is RenameStatus.WARNING
    assert item.destination_path == tmp_path / "Artist_Name - Song_.opus"
    assert item.warnings

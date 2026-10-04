from pathlib import Path

from music_renamer_core import (
    DerivedTemplateFields,
    FilenameTemplate,
    MetadataResolution,
    RenamePlanner,
    RenameStatus,
    TemplateContext,
    TrackMetadata,
)


class FakeReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def test_planner_renders_effective_metadata_through_template_context(
    tmp_path: Path, monkeypatch
) -> None:
    class EffectiveMetadataNormalizer:
        def resolve(self, metadata: TrackMetadata) -> MetadataResolution:
            effective = TrackMetadata(
                artist="TOGENASHI TOGEARI",
                title=metadata.title,
            )
            return MetadataResolution(metadata, effective)

    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw = TrackMetadata(artist="GIRLS BAND CRY Channel", title="arrow")
    contexts: list[TemplateContext] = []
    original_render_context = FilenameTemplate.render_context

    def record_context(
        template: FilenameTemplate, context: TemplateContext
    ) -> str:
        contexts.append(context)
        return original_render_context(template, context)

    def reject_legacy_render(
        template: FilenameTemplate, metadata: TrackMetadata
    ) -> str:
        raise AssertionError("Planner must not call FilenameTemplate.render()")

    monkeypatch.setattr(FilenameTemplate, "render_context", record_context)
    monkeypatch.setattr(FilenameTemplate, "render", reject_legacy_render)

    item = RenamePlanner(
        "【{artist}】 {title}",
        reader=FakeReader({source.name: raw}),
        normalizer=EffectiveMetadataNormalizer(),
    ).plan([source]).items[0]

    assert item.destination_path == tmp_path / "【TOGENASHI TOGEARI】 arrow.opus"
    assert item.metadata is raw
    assert item.effective_metadata is contexts[0].metadata
    assert contexts == [
        TemplateContext(
            metadata=item.effective_metadata,
            derived=DerivedTemplateFields(),
        )
    ]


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


def test_default_planner_omits_optional_derived_without_producing_values(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    metadata = TrackMetadata(title="Song", artist="Artist")
    item = RenamePlanner(
        "{artist} - {title}{% optional %} ({version}){% endoptional %}",
        reader=FakeReader({source.name: metadata}),
    ).plan([source]).items[0]

    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / "Artist - Song.opus"
    assert item.warnings == ()
    assert item.issues == ()
    assert item.metadata is metadata
    assert source.read_bytes() == b"source"


def test_default_planner_required_derived_uses_existing_missing_error(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    item = RenamePlanner(
        "{version}", reader=FakeReader({source.name: TrackMetadata(title="Song")}),
    ).plan([source]).items[0]

    assert item.status is RenameStatus.ERROR
    assert item.destination_path is None
    assert item.errors == ("Missing metadata: version",)
    assert tuple(issue.code for issue in item.issues) == ("filename_generation_failed",)

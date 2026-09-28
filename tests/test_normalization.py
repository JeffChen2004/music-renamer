from dataclasses import FrozenInstanceError
from pathlib import Path
from unicodedata import normalize

import pytest

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    ArtistAliasRuleSetError,
    IdentityMetadataNormalizer,
    MetadataNormalizationPipeline,
    MetadataResolution,
    MetadataTransformation,
    RenamePlanner,
    RenameStatus,
    TrackMetadata,
    validate_artist_alias_rules,
)


class MappingReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def test_empty_rule_set_and_identity_normalizers_preserve_the_raw_object() -> None:
    metadata = TrackMetadata(artist="Artist", title="Song")

    validation = validate_artist_alias_rules(())
    direct = IdentityMetadataNormalizer().resolve(metadata)
    aliases = ArtistAliasNormalizer().resolve(metadata)
    pipeline = MetadataNormalizationPipeline().resolve(metadata)

    assert validation.is_valid
    assert validation.normalized_rules == ()
    assert validation.issues == ()
    for resolution in (direct, aliases, pipeline):
        assert resolution == MetadataResolution(metadata, metadata)
        assert resolution.raw_metadata is metadata
        assert resolution.effective_metadata is metadata
        assert resolution.transformations == ()


def test_exact_alias_preserves_raw_metadata_and_changes_only_effective_artist() -> None:
    metadata = TrackMetadata(
        artist="GIRLS BAND CRY Channel",
        title="arrow",
        album="Album",
        youtube_id="video-id",
        source_url="https://example.invalid/watch?v=video-id",
    )
    normalizer = ArtistAliasNormalizer(
        (ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),)
    )

    resolution = normalizer.resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.raw_metadata.artist == "GIRLS BAND CRY Channel"
    assert resolution.effective_metadata.artist == "TOGENASHI TOGEARI"
    assert resolution.effective_metadata.title == metadata.title
    assert resolution.effective_metadata.album == metadata.album
    assert resolution.effective_metadata.youtube_id == metadata.youtube_id
    assert resolution.effective_metadata.source_url == metadata.source_url
    assert resolution.transformations == (
        MetadataTransformation(
            field="artist",
            before="GIRLS BAND CRY Channel",
            after="TOGENASHI TOGEARI",
            kind="artist_alias",
            rule_key="GIRLS BAND CRY Channel",
        ),
    )
    transformation = resolution.transformations[0]
    assert transformation.field == "artist"
    assert transformation.before == "GIRLS BAND CRY Channel"
    assert transformation.after == "TOGENASHI TOGEARI"
    assert transformation.kind == "artist_alias"
    assert transformation.rule_key == "GIRLS BAND CRY Channel"
    with pytest.raises(FrozenInstanceError):
        transformation.after = "Other"  # type: ignore[misc]


def test_ordered_pipeline_preserves_outer_raw_metadata_and_step_trace() -> None:
    metadata = TrackMetadata(artist="Raw Artist", title="Song")
    pipeline = MetadataNormalizationPipeline(
        (ArtistAliasNormalizer((ArtistAliasRule("Raw Artist", "Canonical"),)),)
    )

    resolution = pipeline.resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.effective_metadata.artist == "Canonical"
    assert resolution.transformations[0].before == "Raw Artist"
    assert resolution.transformations[0].after == "Canonical"


def test_unicode_alias_and_nfc_equivalent_source_match() -> None:
    decomposed = normalize("NFD", "トゲナシトゲアリé")
    canonical = normalize("NFC", "TOGENASHI TOGEARI é")
    normalizer = ArtistAliasNormalizer(
        (ArtistAliasRule(decomposed, normalize("NFD", canonical)),)
    )
    metadata = TrackMetadata(artist=decomposed)

    resolution = normalizer.resolve(metadata)

    assert resolution.raw_metadata.artist == decomposed
    assert resolution.effective_metadata.artist == canonical
    assert resolution.transformations[0].rule_key == normalize("NFC", decomposed)
    assert normalizer.rules == (
        ArtistAliasRule(normalize("NFC", decomposed), canonical),
    )


@pytest.mark.parametrize(
    "artist",
    [
        "girls band cry channel",
        "GIRLS BAND CRY CHANNEL",
        " GIRLS BAND CRY Channel",
        "GIRLS BAND CRY Channel ",
        "GIRLS  BAND CRY Channel",
    ],
)
def test_case_and_whitespace_mismatches_do_not_match(artist: str) -> None:
    normalizer = ArtistAliasNormalizer(
        (ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),)
    )
    metadata = TrackMetadata(artist=artist)

    resolution = normalizer.resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.effective_metadata is metadata
    assert resolution.transformations == ()


def test_multiple_sources_may_share_one_canonical_target() -> None:
    rules = (
        ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),
        ArtistAliasRule("トゲナシトゲアリ", "TOGENASHI TOGEARI"),
    )
    validation = validate_artist_alias_rules(rules)
    normalizer = ArtistAliasNormalizer(rules)

    assert validation.is_valid
    assert validation.normalized_rules == rules
    assert normalizer.resolve(
        TrackMetadata(artist="GIRLS BAND CRY Channel")
    ).effective_metadata.artist == "TOGENASHI TOGEARI"
    assert normalizer.resolve(
        TrackMetadata(artist="トゲナシトゲアリ")
    ).effective_metadata.artist == "TOGENASHI TOGEARI"


def test_missing_artist_is_not_transformed() -> None:
    metadata = TrackMetadata(title="Song")
    resolution = ArtistAliasNormalizer(
        (ArtistAliasRule("Artist", "Canonical"),)
    ).resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.effective_metadata is metadata
    assert resolution.effective_metadata.artist is None
    assert resolution.transformations == ()


def test_topic_suffix_is_only_changed_by_an_explicit_alias() -> None:
    metadata = TrackMetadata(artist="TOGENASHI TOGEARI - Topic")

    unchanged = ArtistAliasNormalizer().resolve(metadata)
    explicit = ArtistAliasNormalizer(
        (
            ArtistAliasRule(
                "TOGENASHI TOGEARI - Topic",
                "TOGENASHI TOGEARI",
            ),
        )
    ).resolve(metadata)

    assert unchanged.effective_metadata is metadata
    assert unchanged.transformations == ()
    assert explicit.effective_metadata.artist == "TOGENASHI TOGEARI"
    assert explicit.transformations[0].kind == "artist_alias"


@pytest.mark.parametrize(
    ("rules", "expected_code"),
    [
        ((ArtistAliasRule("", "Target"),), "empty_source"),
        ((ArtistAliasRule("Source", ""),), "empty_target"),
        (
            (
                ArtistAliasRule("Source", "Target A"),
                ArtistAliasRule("Source", "Target B"),
            ),
            "duplicate_source",
        ),
        ((ArtistAliasRule("Same", "Same"),), "self_alias"),
        (
            (
                ArtistAliasRule("A", "B"),
                ArtistAliasRule("B", "C"),
            ),
            "alias_chain",
        ),
        (
            (
                ArtistAliasRule("A", "B"),
                ArtistAliasRule("B", "A"),
            ),
            "alias_cycle",
        ),
        (
            (
                ArtistAliasRule("A", "B"),
                ArtistAliasRule("B", "C"),
                ArtistAliasRule("C", "A"),
            ),
            "alias_cycle",
        ),
    ],
)
def test_invalid_rule_sets_are_rejected_as_a_whole(
    rules: tuple[ArtistAliasRule, ...], expected_code: str
) -> None:
    validation = validate_artist_alias_rules(rules)

    assert not validation.is_valid
    assert validation.normalized_rules == ()
    assert expected_code in {issue.code for issue in validation.issues}
    with pytest.raises(ArtistAliasRuleSetError) as exc_info:
        ArtistAliasNormalizer(rules)
    assert exc_info.value.issues == validation.issues


def test_planner_renders_effective_artist_but_keeps_raw_metadata(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw = TrackMetadata(
        artist="GIRLS BAND CRY Channel",
        title="arrow",
        album="Raw Album",
    )
    normalizer = ArtistAliasNormalizer(
        (ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),)
    )

    item = RenamePlanner(
        "【{artist}】 {title}",
        reader=MappingReader({source.name: raw}),
        normalizer=normalizer,
    ).plan([source]).items[0]

    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / "【TOGENASHI TOGEARI】 arrow.opus"
    assert item.metadata is raw
    assert item.resolution is not None
    assert item.resolution.raw_metadata is raw
    assert item.effective_metadata is item.resolution.effective_metadata
    assert item.effective_metadata.artist == "TOGENASHI TOGEARI"
    assert item.effective_metadata.title == "arrow"
    assert item.effective_metadata.album == "Raw Album"
    assert item.transformations == item.resolution.transformations


def test_default_planner_uses_identity_resolution(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw = TrackMetadata(artist="Artist", title="Song")

    item = RenamePlanner(reader=MappingReader({source.name: raw})).plan([source]).items[0]

    assert item.metadata is raw
    assert item.resolution == MetadataResolution(raw, raw)
    assert item.resolution.raw_metadata is raw
    assert item.effective_metadata is raw
    assert item.transformations == ()


def test_planner_rejects_a_normalizer_that_replaces_raw_metadata(
    tmp_path: Path,
) -> None:
    class BrokenNormalizer:
        def resolve(self, metadata: TrackMetadata) -> MetadataResolution:
            replacement = TrackMetadata(artist=metadata.artist, title=metadata.title)
            return MetadataResolution(replacement, replacement)

    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw = TrackMetadata(artist="Artist", title="Song")

    item = RenamePlanner(
        reader=MappingReader({source.name: raw}),
        normalizer=BrokenNormalizer(),
    ).plan([source]).items[0]

    assert item.status is RenameStatus.ERROR
    assert item.metadata is raw
    assert item.resolution is None
    assert item.destination_path is None
    assert item.issues[0].code == "metadata_normalization_failed"


def test_alias_collisions_are_still_rejected_by_the_planner(tmp_path: Path) -> None:
    first = tmp_path / "first.opus"
    second = tmp_path / "second.opus"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    reader = MappingReader(
        {
            first.name: TrackMetadata(artist="A", title="Same Song"),
            second.name: TrackMetadata(artist="B", title="Same Song"),
        }
    )
    normalizer = ArtistAliasNormalizer(
        (
            ArtistAliasRule("A", "CANONICAL"),
            ArtistAliasRule("B", "CANONICAL"),
        )
    )

    plan = RenamePlanner(reader=reader, normalizer=normalizer).plan([first, second])

    assert not plan.is_safe
    assert [item.status for item in plan.items] == [
        RenameStatus.ERROR,
        RenameStatus.ERROR,
    ]
    assert {
        item.destination_path for item in plan.items
    } == {tmp_path / "CANONICAL - Same Song.opus"}
    assert all(
        "duplicate_destination" in {issue.code for issue in item.issues}
        for item in plan.items
    )

from dataclasses import FrozenInstanceError
from pathlib import Path
from unicodedata import normalize

import pytest

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    MetadataNormalizationError,
    MetadataNormalizationPipeline,
    MetadataTransformation,
    RenamePlanner,
    RenameStatus,
    TitleCleanupNormalizer,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TitleCleanupRuleSetError,
    TrackMetadata,
    validate_title_cleanup_rules,
)


OFFICIAL_PREFIX = "【Official Music Video】"
ANIME_SUFFIX = " - アニメ「ガールズバンドクライ」"


class MappingReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def prefix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


def test_empty_title_cleanup_rule_set_is_valid_and_is_an_identity() -> None:
    metadata = TrackMetadata(artist="Artist", title="Song")

    validation = validate_title_cleanup_rules(())
    resolution = TitleCleanupNormalizer().resolve(metadata)

    assert validation.is_valid
    assert validation.normalized_rules == ()
    assert validation.issues == ()
    assert resolution.raw_metadata is metadata
    assert resolution.effective_metadata is metadata
    assert resolution.transformations == ()


def test_valid_prefix_and_suffix_rules_preserve_declaration_order() -> None:
    rules = (suffix(" outro"), prefix("intro "), suffix(" end"))

    validation = validate_title_cleanup_rules(rules)

    assert validation.is_valid
    assert validation.normalized_rules == rules
    assert TitleCleanupNormalizer(rules).rules == rules
    with pytest.raises(FrozenInstanceError):
        rules[0].text = "changed"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("text", "expected_code"),
    [("", "empty_text"), (" \t\r\n", "whitespace_text")],
)
def test_empty_and_whitespace_only_rule_text_is_rejected(
    text: str, expected_code: str
) -> None:
    rules = (prefix(text),)

    validation = validate_title_cleanup_rules(rules)

    assert not validation.is_valid
    assert validation.normalized_rules == ()
    assert validation.issues[0].code == expected_code
    assert validation.issues[0].rule_index == 0
    with pytest.raises(TitleCleanupRuleSetError) as exc_info:
        TitleCleanupNormalizer(rules)
    assert exc_info.value.issues == validation.issues


def test_nfc_equivalent_duplicate_rule_is_rejected() -> None:
    composed = "Café "
    decomposed = normalize("NFD", composed)

    validation = validate_title_cleanup_rules(
        (prefix(decomposed), prefix(composed))
    )

    assert not validation.is_valid
    assert validation.normalized_rules == ()
    assert validation.issues == (
        validation.issues[0],
    )
    assert validation.issues[0].code == "duplicate_rule"
    assert validation.issues[0].rule_index == 1


def test_same_text_with_different_rule_kinds_is_allowed() -> None:
    rules = (prefix("X"), suffix("X"))

    validation = validate_title_cleanup_rules(rules)

    assert validation.is_valid
    assert validation.normalized_rules == rules


def test_rule_text_is_canonicalized_to_nfc_without_trimming() -> None:
    decomposed = normalize("NFD", " Préfixé ")

    validation = validate_title_cleanup_rules((prefix(decomposed),))

    assert validation.normalized_rules == (prefix(normalize("NFC", decomposed)),)
    assert validation.normalized_rules[0].text.startswith(" ")
    assert validation.normalized_rules[0].text.endswith(" ")


def test_none_title_is_a_no_op_without_a_transformation() -> None:
    metadata = TrackMetadata(artist="Artist", title=None)

    resolution = TitleCleanupNormalizer((prefix("Prefix"),)).resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.effective_metadata is metadata
    assert resolution.effective_metadata.title is None
    assert resolution.transformations == ()


def test_prefix_hit_removes_once_and_changes_only_effective_title() -> None:
    raw_title = f"{OFFICIAL_PREFIX}{OFFICIAL_PREFIX}Song"
    metadata = TrackMetadata(
        artist="Artist",
        title=raw_title,
        album="Album",
        youtube_id="video-id",
        source_url="https://example.invalid/watch?v=video-id",
    )

    resolution = TitleCleanupNormalizer((prefix(OFFICIAL_PREFIX),)).resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.raw_metadata.title == raw_title
    assert resolution.effective_metadata is not metadata
    assert resolution.effective_metadata.title == f"{OFFICIAL_PREFIX}Song"
    assert resolution.effective_metadata.artist == metadata.artist
    assert resolution.effective_metadata.album == metadata.album
    assert resolution.effective_metadata.youtube_id == metadata.youtube_id
    assert resolution.effective_metadata.source_url == metadata.source_url
    assert resolution.transformations == (
        MetadataTransformation(
            field="title",
            before=raw_title,
            after=f"{OFFICIAL_PREFIX}Song",
            kind="title_remove_prefix",
            rule_key=f"remove_prefix:{OFFICIAL_PREFIX}",
        ),
    )


def test_suffix_hit_removes_once() -> None:
    title = f"Song{ANIME_SUFFIX}{ANIME_SUFFIX}"

    resolution = TitleCleanupNormalizer((suffix(ANIME_SUFFIX),)).resolve(
        TrackMetadata(title=title)
    )

    assert resolution.effective_metadata.title == f"Song{ANIME_SUFFIX}"
    assert resolution.transformations[0].kind == "title_remove_suffix"
    assert resolution.transformations[0].rule_key == f"remove_suffix:{ANIME_SUFFIX}"


@pytest.mark.parametrize(
    ("rule", "title"),
    [
        (prefix("Official "), "official Song"),
        (suffix(" END"), "Song end"),
        (prefix("Prefix"), " PrefixSong"),
        (suffix("Suffix"), "SongSuffix "),
    ],
)
def test_no_match_is_an_exact_case_sensitive_no_op(
    rule: TitleCleanupRule, title: str
) -> None:
    metadata = TrackMetadata(title=title)

    resolution = TitleCleanupNormalizer((rule,)).resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.effective_metadata is metadata
    assert resolution.transformations == ()


def test_nfd_title_matches_nfc_rule_and_raw_representation_is_preserved() -> None:
    raw_prefix = normalize("NFD", "Café ")
    raw_title = f"{raw_prefix}曲"
    metadata = TrackMetadata(title=raw_title)
    normalizer = TitleCleanupNormalizer((prefix("Café "),))

    resolution = normalizer.resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.raw_metadata.title == raw_title
    assert resolution.effective_metadata.title == "曲"
    assert normalizer.rules == (prefix("Café "),)
    assert resolution.transformations[0].before == raw_title


def test_multiple_rules_execute_and_trace_in_declaration_order() -> None:
    metadata = TrackMetadata(title="A C Song B")
    rules = (prefix("A "), suffix(" B"), prefix("C "))

    resolution = TitleCleanupNormalizer(rules).resolve(metadata)

    assert resolution.effective_metadata.title == "Song"
    assert [item.before for item in resolution.transformations] == [
        "A C Song B",
        "C Song B",
        "C Song",
    ]
    assert [item.after for item in resolution.transformations] == [
        "C Song B",
        "C Song",
        "Song",
    ]
    assert [item.rule_key for item in resolution.transformations] == [
        "remove_prefix:A ",
        "remove_suffix: B",
        "remove_prefix:C ",
    ]


@pytest.mark.parametrize(
    ("title", "rule"),
    [("Prefix", prefix("Prefix")), ("Prefix   ", prefix("Prefix"))],
)
def test_cleanup_to_empty_or_whitespace_raises_structured_error(
    title: str, rule: TitleCleanupRule
) -> None:
    metadata = TrackMetadata(title=title)

    with pytest.raises(MetadataNormalizationError) as exc_info:
        TitleCleanupNormalizer((rule,)).resolve(metadata)

    assert exc_info.value.code == "normalized_title_empty"
    assert exc_info.value.message == (
        "Title cleanup produced an empty or whitespace-only title"
    )


def test_artist_alias_then_title_cleanup_preserves_pipeline_order_and_raw() -> None:
    raw_title = f"{OFFICIAL_PREFIX}トゲナシトゲアリ「偽りの理」{ANIME_SUFFIX}"
    metadata = TrackMetadata(
        artist="GIRLS BAND CRY Channel",
        title=raw_title,
        album="Album",
    )
    pipeline = MetadataNormalizationPipeline(
        (
            ArtistAliasNormalizer(
                (ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),)
            ),
            TitleCleanupNormalizer(
                (prefix(OFFICIAL_PREFIX), suffix(ANIME_SUFFIX))
            ),
        )
    )

    resolution = pipeline.resolve(metadata)

    assert resolution.raw_metadata is metadata
    assert resolution.raw_metadata.artist == "GIRLS BAND CRY Channel"
    assert resolution.raw_metadata.title == raw_title
    assert resolution.effective_metadata.artist == "TOGENASHI TOGEARI"
    assert resolution.effective_metadata.title == "トゲナシトゲアリ「偽りの理」"
    assert [item.kind for item in resolution.transformations] == [
        "artist_alias",
        "title_remove_prefix",
        "title_remove_suffix",
    ]


def test_title_cleanup_does_not_depend_on_artist() -> None:
    normalizer = TitleCleanupNormalizer((prefix(OFFICIAL_PREFIX),))

    without_artist = normalizer.resolve(
        TrackMetadata(title=f"{OFFICIAL_PREFIX}Song")
    )
    with_artist = normalizer.resolve(
        TrackMetadata(artist="Unrelated", title=f"{OFFICIAL_PREFIX}Song")
    )

    assert without_artist.effective_metadata.title == "Song"
    assert with_artist.effective_metadata.title == "Song"


def test_official_music_video_and_anime_suffix_examples_are_generic_rules() -> None:
    normalizer = TitleCleanupNormalizer(
        (prefix(OFFICIAL_PREFIX), suffix(ANIME_SUFFIX))
    )
    raw = TrackMetadata(
        title=f"{OFFICIAL_PREFIX}トゲナシトゲアリ「偽りの理」{ANIME_SUFFIX}"
    )

    resolution = normalizer.resolve(raw)

    assert resolution.raw_metadata.title == raw.title
    assert resolution.effective_metadata.title == "トゲナシトゲアリ「偽りの理」"
    assert len(resolution.transformations) == 2


def test_planner_uses_alias_and_cleaned_title_for_formal_destination(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw = TrackMetadata(
        artist="GIRLS BAND CRY Channel",
        title=f"{OFFICIAL_PREFIX}トゲナシトゲアリ「偽りの理」{ANIME_SUFFIX}",
    )
    pipeline = MetadataNormalizationPipeline(
        (
            ArtistAliasNormalizer(
                (ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),)
            ),
            TitleCleanupNormalizer(
                (prefix(OFFICIAL_PREFIX), suffix(ANIME_SUFFIX))
            ),
        )
    )

    item = RenamePlanner(
        "【{artist}】 {title}",
        reader=MappingReader({source.name: raw}),
        normalizer=pipeline,
    ).plan([source]).items[0]

    assert item.status is RenameStatus.READY
    assert item.destination_path == (
        tmp_path / "【TOGENASHI TOGEARI】 トゲナシトゲアリ「偽りの理」.opus"
    )
    assert item.metadata is raw
    assert item.effective_metadata is not None
    assert item.effective_metadata.title == "トゲナシトゲアリ「偽りの理」"
    assert [item.kind for item in item.transformations] == [
        "artist_alias",
        "title_remove_prefix",
        "title_remove_suffix",
    ]


def test_planner_converts_empty_normalized_title_to_a_structured_item_issue(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw = TrackMetadata(artist="Artist", title=OFFICIAL_PREFIX)

    plan = RenamePlanner(
        reader=MappingReader({source.name: raw}),
        normalizer=TitleCleanupNormalizer((prefix(OFFICIAL_PREFIX),)),
    ).plan([source])
    item = plan.items[0]

    assert not plan.is_safe
    assert item.status is RenameStatus.ERROR
    assert item.destination_path is None
    assert item.metadata is raw
    assert item.resolution is None
    assert item.issues[0].code == "normalized_title_empty"
    assert item.errors == (
        "Title cleanup produced an empty or whitespace-only title",
    )


def test_sanitization_still_runs_after_title_cleanup(tmp_path: Path) -> None:
    source = tmp_path / "source.m4a"
    source.write_bytes(b"source")
    raw = TrackMetadata(artist="Artist", title=f"{OFFICIAL_PREFIX}arrow?")

    item = RenamePlanner(
        reader=MappingReader({source.name: raw}),
        normalizer=TitleCleanupNormalizer((prefix(OFFICIAL_PREFIX),)),
    ).plan([source]).items[0]

    assert item.status is RenameStatus.WARNING
    assert item.destination_path == tmp_path / "Artist - arrow_.m4a"
    assert item.warnings == ("Filename was adjusted for Windows compatibility",)


def test_cleanup_collision_is_left_to_planner_duplicate_detection(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.opus"
    second = tmp_path / "second.opus"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    reader = MappingReader(
        {
            first.name: TrackMetadata(
                artist="Artist", title="Song [Official MV]"
            ),
            second.name: TrackMetadata(artist="Artist", title="Song [Lyrics]"),
        }
    )
    normalizer = TitleCleanupNormalizer(
        (suffix(" [Official MV]"), suffix(" [Lyrics]"))
    )

    plan = RenamePlanner(reader=reader, normalizer=normalizer).plan([first, second])

    assert not plan.is_safe
    assert [item.status for item in plan.items] == [
        RenameStatus.ERROR,
        RenameStatus.ERROR,
    ]
    assert {item.destination_path for item in plan.items} == {
        tmp_path / "Artist - Song.opus"
    }
    assert all(
        "duplicate_destination" in {issue.code for issue in item.issues}
        for item in plan.items
    )

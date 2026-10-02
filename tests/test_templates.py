from dataclasses import FrozenInstanceError, dataclass, fields

import pytest

import music_renamer_core.templates as template_module
from music_renamer_core import (
    DerivedTemplateFields,
    FilenameTemplate,
    MissingTemplateValueError,
    SUPPORTED_TEMPLATE_FIELDS,
    TEMPLATE_FIELD_DEFINITIONS,
    TemplateError,
    TemplateFieldDefinition,
    TemplateFieldSource,
    TemplateContext,
    TemplateValidationIssue,
    TemplateValidationResult,
    TrackMetadata,
    validate_filename_template,
)


def test_template_rendering() -> None:
    template = FilenameTemplate("{artist} - {title}")
    metadata = TrackMetadata(title="アイドル", artist="YOASOBI")

    assert template.render(metadata) == "YOASOBI - アイドル"


def test_render_context_is_canonical_for_all_existing_fields() -> None:
    values = {
        field_name: f"value-{field_name}"
        for field_name in EXPECTED_TEMPLATE_FIELDS
    }
    metadata = TrackMetadata(**values)
    template = FilenameTemplate(
        " | ".join(f"{{{field_name}}}" for field_name in EXPECTED_TEMPLATE_FIELDS)
    )

    assert template.render(metadata) == template.render_context(
        TemplateContext(metadata=metadata)
    )


def test_render_and_render_context_preserve_unicode_output() -> None:
    metadata = TrackMetadata(title="アイドル", artist="YOASOBI")
    template = FilenameTemplate("【{artist}】 {title}")

    assert template.render(metadata) == "【YOASOBI】 アイドル"
    assert template.render_context(TemplateContext(metadata=metadata)) == (
        "【YOASOBI】 アイドル"
    )


@pytest.mark.parametrize(
    "pattern",
    [
        "【{artist}】",
        "[{artist}]",
        "({artist})",
        "「{title}」",
        "『{title}』",
        "{{ }} {title}",
    ],
)
def test_render_paths_preserve_brackets_and_literal_braces(pattern: str) -> None:
    metadata = TrackMetadata(title="曲", artist="歌手")
    template = FilenameTemplate(pattern)

    assert template.render(metadata) == template.render_context(
        TemplateContext(metadata=metadata)
    )


@pytest.mark.parametrize(
    "metadata",
    [
        TrackMetadata(title="Song"),
        TrackMetadata(artist="Artist"),
        TrackMetadata(),
    ],
)
def test_render_paths_preserve_missing_value_errors(
    metadata: TrackMetadata,
) -> None:
    template = FilenameTemplate()

    with pytest.raises(MissingTemplateValueError) as metadata_error:
        template.render(metadata)
    with pytest.raises(MissingTemplateValueError) as context_error:
        template.render_context(TemplateContext(metadata=metadata))

    assert context_error.value.missing_fields == metadata_error.value.missing_fields
    assert str(context_error.value) == str(metadata_error.value)


def test_template_context_is_immutable_and_has_deterministic_equality() -> None:
    metadata = TrackMetadata(title="Song", artist="Artist")
    first = TemplateContext(metadata=metadata)
    second = TemplateContext(metadata=metadata)

    assert first == second
    assert repr(first) == repr(second)
    assert first.derived == DerivedTemplateFields()
    assert first.metadata is metadata
    assert metadata == TrackMetadata(title="Song", artist="Artist")
    with pytest.raises(FrozenInstanceError):
        first.metadata = TrackMetadata()
    with pytest.raises((FrozenInstanceError, TypeError)):
        first.derived.version = "Live"


def test_template_context_rejects_arbitrary_mapping_injection() -> None:
    with pytest.raises(TypeError, match="derived must be DerivedTemplateFields"):
        TemplateContext(
            metadata=TrackMetadata(),
            derived={"version": "Live"},  # type: ignore[arg-type]
        )


def test_context_resolution_uses_only_registered_catalog_fields() -> None:
    values = {
        field_name: f"value-{field_name}"
        for field_name in EXPECTED_TEMPLATE_FIELDS
    }
    context = TemplateContext(metadata=TrackMetadata(**values))

    assert template_module._resolve_template_values(context) == values
    assert set(template_module._resolve_template_values(context)) == set(
        SUPPORTED_TEMPLATE_FIELDS
    )
    assert not hasattr(context, "values")


@pytest.mark.parametrize(
    ("metadata", "missing"),
    [
        (TrackMetadata(title="Song"), ("artist",)),
        (TrackMetadata(artist="Artist"), ("title",)),
        (TrackMetadata(), ("artist", "title")),
    ],
)
def test_missing_artist_or_title(metadata: TrackMetadata, missing: tuple[str, ...]) -> None:
    with pytest.raises(MissingTemplateValueError) as exc_info:
        FilenameTemplate().render(metadata)

    assert exc_info.value.missing_fields == missing


def test_future_placeholders_are_already_supported() -> None:
    metadata = TrackMetadata(album="Album", track_number="02", title="Song")
    assert FilenameTemplate("{track_number} - {album} - {title}").render(metadata) == (
        "02 - Album - Song"
    )


EXPECTED_TEMPLATE_FIELDS = (
    "title",
    "artist",
    "album",
    "track_number",
    "date",
    "youtube_id",
    "source_url",
    "playlist_title",
    "playlist_index",
    "playlist_id",
    "source_format_id",
    "source_codec",
    "source_abr",
    "source_client",
    "source_quality",
    "download_date",
)


def test_supported_field_catalog_is_complete_ordered_and_explicit() -> None:
    assert SUPPORTED_TEMPLATE_FIELDS == EXPECTED_TEMPLATE_FIELDS
    assert SUPPORTED_TEMPLATE_FIELDS == tuple(
        definition.name for definition in TEMPLATE_FIELD_DEFINITIONS
    )


def test_template_field_catalog_is_unique_and_targets_metadata_attributes() -> None:
    metadata_attributes = {field.name for field in fields(TrackMetadata)}
    names = [definition.name for definition in TEMPLATE_FIELD_DEFINITIONS]

    assert len(TEMPLATE_FIELD_DEFINITIONS) == 16
    assert len(names) == len(set(names))
    assert all(
        definition.source is TemplateFieldSource.METADATA
        for definition in TEMPLATE_FIELD_DEFINITIONS
    )
    assert all(
        definition.attribute in metadata_attributes
        for definition in TEMPLATE_FIELD_DEFINITIONS
    )


def test_track_metadata_like_field_does_not_auto_register(monkeypatch) -> None:
    @dataclass(frozen=True)
    class FutureTrackMetadata:
        future_catalog_field: str | None = None

    assert "future_catalog_field" in {
        field.name for field in fields(FutureTrackMetadata)
    }

    monkeypatch.setattr(template_module, "TrackMetadata", FutureTrackMetadata)

    assert "future_catalog_field" not in SUPPORTED_TEMPLATE_FIELDS
    assert not validate_filename_template("{future_catalog_field}").is_valid


def test_unknown_derived_like_field_remains_invalid() -> None:
    assert not validate_filename_template("{version}").is_valid


@pytest.mark.parametrize(
    "definitions",
    [
        (
            TemplateFieldDefinition(
                "title", TemplateFieldSource.METADATA, "title"
            ),
            TemplateFieldDefinition(
                "title", TemplateFieldSource.METADATA, "artist"
            ),
        ),
        (
            TemplateFieldDefinition(
                "Bad-Name", TemplateFieldSource.METADATA, "title"
            ),
        ),
        (
            TemplateFieldDefinition(
                "future_field", TemplateFieldSource.METADATA, "missing"
            ),
        ),
        (
            TemplateFieldDefinition(
                "version", TemplateFieldSource.DERIVED, "version"
            ),
        ),
    ],
)
def test_invalid_catalog_definitions_fail_fast(
    definitions: tuple[TemplateFieldDefinition, ...],
) -> None:
    with pytest.raises(ValueError):
        template_module._validate_template_field_definitions(definitions)


@pytest.mark.parametrize(
    ("pattern", "used_fields"),
    [
        ("{artist} - {title}", ("artist", "title")),
        ("【{artist}】 {title}", ("artist", "title")),
        ("{artist} - {artist}", ("artist",)),
        ("{{literal}} - {title}", ("title",)),
        ("前奏 【{artist}】 {title}", ("artist", "title")),
    ],
)
def test_valid_templates_return_ordered_deduplicated_fields(
    pattern: str, used_fields: tuple[str, ...]
) -> None:
    result = validate_filename_template(pattern)

    assert result == TemplateValidationResult(True, used_fields, ())
    assert FilenameTemplate(pattern).used_fields == used_fields


@pytest.mark.parametrize("field_name", EXPECTED_TEMPLATE_FIELDS)
def test_every_supported_field_validates_individually(field_name: str) -> None:
    result = validate_filename_template("{" + field_name + "}")

    assert result.is_valid
    assert result.used_fields == (field_name,)
    assert result.issues == ()


@pytest.mark.parametrize(
    ("pattern", "issue_code"),
    [
        ("", "empty_template"),
        ("   ", "empty_template"),
        ("literal only", "no_placeholder"),
        ("{{artist}}", "no_placeholder"),
        ("{unknown}", "unknown_placeholder"),
        ("{artist", "malformed_template"),
        ("artist}", "malformed_template"),
        ("{artist:>10}", "unsupported_format_spec"),
        ("{artist!r}", "unsupported_conversion"),
        ("{artist.name}", "unsupported_attribute_access"),
        ("{artist[0]}", "unsupported_index_access"),
    ],
)
def test_invalid_templates_return_stable_issue_codes(
    pattern: str, issue_code: str
) -> None:
    result = validate_filename_template(pattern)

    assert not result.is_valid
    assert result.used_fields == ()
    assert len(result.issues) == 1
    assert result.issues[0].code == issue_code
    assert result.issues[0].message
    assert isinstance(result.issues[0], TemplateValidationIssue)


@pytest.mark.parametrize(
    "pattern",
    [
        "{artist} - {title}",
        "【{artist}】 {title}",
        "{artist} - {artist}",
        "{{literal}} - {title}",
        *["{" + field_name + "}" for field_name in EXPECTED_TEMPLATE_FIELDS],
    ],
)
def test_valid_result_matches_filename_template_construction(pattern: str) -> None:
    assert validate_filename_template(pattern).is_valid
    assert isinstance(FilenameTemplate(pattern), FilenameTemplate)


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "   ",
        "literal only",
        "{unknown}",
        "{artist",
        "artist}",
        "{artist:>10}",
        "{artist!r}",
        "{artist.name}",
        "{artist[0]}",
    ],
)
def test_invalid_result_preserves_template_error_contract(pattern: str) -> None:
    assert not validate_filename_template(pattern).is_valid
    with pytest.raises(TemplateError):
        FilenameTemplate(pattern)

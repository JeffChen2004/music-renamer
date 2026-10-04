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

    assert template_module._resolve_template_values(context) == {
        **values,
        **dict.fromkeys(EXPECTED_DERIVED_FIELDS),
    }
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

EXPECTED_DERIVED_FIELDS = ("version", "performer", "media_type", "title_artist")


def test_supported_field_catalog_is_complete_ordered_and_explicit() -> None:
    assert SUPPORTED_TEMPLATE_FIELDS == (
        EXPECTED_TEMPLATE_FIELDS + EXPECTED_DERIVED_FIELDS
    )
    assert SUPPORTED_TEMPLATE_FIELDS == tuple(
        definition.name for definition in TEMPLATE_FIELD_DEFINITIONS
    )


def test_template_field_catalog_is_unique_and_targets_metadata_attributes() -> None:
    metadata_attributes = {field.name for field in fields(TrackMetadata)}
    names = [definition.name for definition in TEMPLATE_FIELD_DEFINITIONS]

    assert len(TEMPLATE_FIELD_DEFINITIONS) == 20
    assert len(names) == len(set(names))
    assert all(
        definition.source is TemplateFieldSource.METADATA
        for definition in TEMPLATE_FIELD_DEFINITIONS[:16]
    )
    assert all(
        definition.attribute in metadata_attributes
        for definition in TEMPLATE_FIELD_DEFINITIONS[:16]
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
    assert not validate_filename_template("{related_work}").is_valid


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
                "future_derived", TemplateFieldSource.DERIVED, "missing"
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


def test_private_parser_preserves_required_and_optional_fragment_order() -> None:
    parsed = template_module._parse_optional_template(
        "【{artist}】 {title}{% optional %} [{album}]{% endoptional %} tail"
    )

    assert parsed.issues == ()
    assert parsed.has_stable_base
    assert parsed.used_fields == ("artist", "title", "album")
    assert parsed.fragments == (
        template_module._RequiredFragment(
            "【{artist}】 {title}", ("artist", "title")
        ),
        template_module._OptionalSegment(" [{album}]", ("album",)),
        template_module._RequiredFragment(" tail", ()),
    )


def test_private_parser_accepts_adjacent_optional_segments() -> None:
    parsed = template_module._parse_optional_template(
        "{title}"
        "{% optional %} [{album}]{% endoptional %}"
        "{% optional %} ({date}){% endoptional %}"
    )

    assert parsed.issues == ()
    assert parsed.fragments == (
        template_module._RequiredFragment("{title}", ("title",)),
        template_module._OptionalSegment(" [{album}]", ("album",)),
        template_module._OptionalSegment(" ({date})", ("date",)),
    )


def test_private_parser_extracts_multifield_dependencies_and_deduplicates() -> None:
    parsed = template_module._parse_optional_template(
        "{artist} - {title}"
        "{% optional %} [{album} - {date} - {album}]{% endoptional %}"
        " - {artist}"
    )

    assert parsed.issues == ()
    assert parsed.used_fields == ("artist", "title", "album", "date")
    assert parsed.fragments[1].referenced_fields == ("album", "date")


@pytest.mark.parametrize(
    ("pattern", "expected_source", "expected_fields"),
    [
        (
            "{title} {{% optional %}} {album}",
            "{title} {{% optional %}} {album}",
            ("title", "album"),
        ),
        (
            "{title}{% optional %} {{{album}}}{% endoptional %}",
            " {{{album}}}",
            ("album",),
        ),
    ],
)
def test_private_parser_preserves_escaped_directives_and_literal_braces(
    pattern: str, expected_source: str, expected_fields: tuple[str, ...]
) -> None:
    parsed = template_module._parse_optional_template(pattern)

    assert parsed.issues == ()
    matching_fragment = parsed.fragments[-1]
    assert matching_fragment.source == expected_source
    assert matching_fragment.referenced_fields == expected_fields


@pytest.mark.parametrize(
    ("pattern", "issue_code"),
    [
        ("{title}{% optional", "malformed_optional_syntax"),
        ("{title}{% maybe %}{album}", "malformed_optional_syntax"),
        ("{title}{% endoptional %}", "unexpected_optional_end"),
        (
            "{title}{% optional %}{album}",
            "unterminated_optional_segment",
        ),
        (
            "{title}{% optional",
            "malformed_optional_syntax",
        ),
        (
            "{title}{% endoptional %}",
            "unexpected_optional_end",
        ),
        (
            "{title}{% optional %}A{% optional %}{album}"
            "{% endoptional %}{% endoptional %}",
            "nested_optional_not_supported",
        ),
        (
            "{title}{% optional %} [bonus]{% endoptional %}",
            "optional_segment_no_placeholder",
        ),
        (
            "{% optional %}{album}{% endoptional %}",
            "optional_template_has_no_base",
        ),
    ],
)
def test_private_parser_returns_structured_grammar_issues(
    pattern: str, issue_code: str
) -> None:
    parsed = template_module._parse_optional_template(pattern)

    assert len(parsed.issues) == 1
    assert parsed.issues[0].code == issue_code
    assert parsed.issues[0].message


@pytest.mark.parametrize(
    "pattern",
    [
        "{title}{% optional %} ({album}){% endoptional %}",
        "Track{% optional %} - {album}{% endoptional %}",
    ],
)
def test_private_parser_detects_stable_base(pattern: str) -> None:
    parsed = template_module._parse_optional_template(pattern)

    assert parsed.has_stable_base
    assert parsed.issues == ()


@pytest.mark.parametrize(
    ("pattern", "issue_code"),
    [
        (
            "{title}{% optional %} {unknown}{% endoptional %}",
            "unknown_placeholder",
        ),
        (
            "{title}{% optional %} {album:>10}{% endoptional %}",
            "unsupported_format_spec",
        ),
        (
            "{title}{% optional %} {album!r}{% endoptional %}",
            "unsupported_conversion",
        ),
        (
            "{title}{% optional %} {album.name}{% endoptional %}",
            "unsupported_attribute_access",
        ),
        (
            "{title}{% optional %} {album[0]}{% endoptional %}",
            "unsupported_index_access",
        ),
        (
            "{title}{% optional %} {album{% endoptional %}",
            "malformed_template",
        ),
    ],
)
def test_private_parser_reuses_formatter_fragment_validation(
    pattern: str, issue_code: str
) -> None:
    parsed = template_module._parse_optional_template(pattern)

    assert len(parsed.issues) == 1
    assert parsed.issues[0].code == issue_code


def test_private_parser_accepts_ascii_whitespace_inside_directives() -> None:
    parsed = template_module._parse_optional_template(
        "{title}{%\t optional \r\n%} ({album}){%  endoptional\v %}"
    )

    assert parsed.issues == ()
    assert parsed.used_fields == ("title", "album")


@pytest.mark.parametrize(
    "pattern",
    [
        "【{artist}】 {title}",
        "[{artist}]",
        "({artist})",
        "「{title}」",
        "『{title}』",
        "{{literal}} {title}",
    ],
)
def test_private_parser_preserves_existing_template_compatibility(
    pattern: str,
) -> None:
    parsed = template_module._parse_optional_template(pattern)

    assert parsed.issues == ()
    assert parsed.fragments == (
        template_module._RequiredFragment(pattern, parsed.used_fields),
    )


def test_optional_syntax_is_accepted_by_public_validation_and_renderer() -> None:
    pattern = "{title}{% optional %} ({album}){% endoptional %}"

    result = validate_filename_template(pattern)

    assert result == TemplateValidationResult(
        is_valid=True,
        used_fields=("title", "album"),
        issues=(),
    )
    assert FilenameTemplate(pattern).render(
        TrackMetadata(title="Song", album="Album")
    ) == "Song (Album)"


@pytest.mark.parametrize(
    "pattern",
    [
        "{title}{% optional %} ({album}){% endoptional %}",
        "{title}{% optional %} ({album}){% endoptional %}"
        "{% optional %} [{date}]{% endoptional %}",
        "【{artist}】 {title}{% optional %} 「{album}」{% endoptional %}",
    ],
)
def test_public_validation_accepts_valid_optional_templates(pattern: str) -> None:
    result = validate_filename_template(pattern)

    assert result.is_valid
    assert result.issues == ()
    assert FilenameTemplate(pattern).used_fields == result.used_fields


@pytest.mark.parametrize(
    ("pattern", "issue_code"),
    [
        (
            "{title}{% optional %}A{% optional %}{album}"
            "{% endoptional %}{% endoptional %}",
            "nested_optional_not_supported",
        ),
        (
            "{title}{% optional %}{album}",
            "unterminated_optional_segment",
        ),
        (
            "{title}{% optional %} (Cover){% endoptional %}",
            "optional_segment_no_placeholder",
        ),
        (
            "{% optional %}{album}{% endoptional %}",
            "optional_template_has_no_base",
        ),
        (
            "{title}{% optional %}{unknown}{% endoptional %}",
            "unknown_placeholder",
        ),
        (
            "{title}{% optional %}{album:>10}{% endoptional %}",
            "unsupported_format_spec",
        ),
        (
            "{title}{% optional %}{album!r}{% endoptional %}",
            "unsupported_conversion",
        ),
        (
            "{title}{% optional %}{album.name}{% endoptional %}",
            "unsupported_attribute_access",
        ),
        (
            "{title}{% optional %}{album[0]}{% endoptional %}",
            "unsupported_index_access",
        ),
    ],
)
def test_public_validation_exposes_optional_issue_codes(
    pattern: str, issue_code: str
) -> None:
    result = validate_filename_template(pattern)

    assert not result.is_valid
    assert result.used_fields == ()
    assert result.issues[0].code == issue_code
    with pytest.raises(TemplateError) as exc_info:
        FilenameTemplate(pattern)
    assert str(exc_info.value) == result.issues[0].message


@pytest.mark.parametrize(
    ("album", "expected"),
    [
        ("Album", "Song (Album)"),
        (None, "Song"),
        ("", "Song"),
        (" ", "Song ( )"),
    ],
)
def test_optional_segment_presence_uses_existing_missing_value_semantics(
    album: str | None, expected: str
) -> None:
    template = FilenameTemplate(
        "{title}{% optional %} ({album}){% endoptional %}"
    )

    assert template.render(TrackMetadata(title="Song", album=album)) == expected


def test_required_missing_still_raises_and_optional_missing_does_not() -> None:
    required = FilenameTemplate("{title} - {album}")
    optional = FilenameTemplate(
        "{title}{% optional %} - {album}{% endoptional %}"
    )
    metadata = TrackMetadata(title="Song")

    with pytest.raises(MissingTemplateValueError) as exc_info:
        required.render(metadata)

    assert exc_info.value.missing_fields == ("album",)
    assert str(exc_info.value) == "Missing metadata: album"
    assert optional.render(metadata) == "Song"


@pytest.mark.parametrize(
    ("album", "date", "expected"),
    [
        ("Album", "2026", "Song [Album - 2026]"),
        (None, "2026", "Song"),
        ("Album", None, "Song"),
        (None, None, "Song"),
    ],
)
def test_multifield_optional_segment_is_all_or_nothing(
    album: str | None, date: str | None, expected: str
) -> None:
    template = FilenameTemplate(
        "{title}{% optional %} [{album} - {date}]{% endoptional %}"
    )

    assert template.render(
        TrackMetadata(title="Song", album=album, date=date)
    ) == expected


@pytest.mark.parametrize(
    ("album", "date", "expected"),
    [
        ("Album", "2026", "Song (Album) [2026]"),
        ("Album", None, "Song (Album)"),
        (None, "2026", "Song [2026]"),
        (None, None, "Song"),
    ],
)
def test_multiple_optional_segments_are_evaluated_independently(
    album: str | None, date: str | None, expected: str
) -> None:
    template = FilenameTemplate(
        "{title}"
        "{% optional %} ({album}){% endoptional %}"
        "{% optional %} [{date}]{% endoptional %}"
    )

    assert template.render(
        TrackMetadata(title="Song", album=album, date=date)
    ) == expected


def test_optional_used_fields_include_all_fields_in_first_seen_order() -> None:
    pattern = (
        "{artist}{% optional %}{album}{% endoptional %}{title}"
        "{% optional %}{artist}{% endoptional %}"
    )

    result = validate_filename_template(pattern)

    assert result.used_fields == ("artist", "album", "title")
    assert FilenameTemplate(pattern).used_fields == result.used_fields


def test_public_optional_rendering_preserves_escaped_braces() -> None:
    escaped_directive = FilenameTemplate("{{% optional %}} {title}")
    optional_braces = FilenameTemplate(
        "{title}{% optional %} {{{album}}}{% endoptional %}"
    )

    assert escaped_directive.render(TrackMetadata(title="Song")) == (
        "{% optional %} Song"
    )
    assert optional_braces.render(
        TrackMetadata(title="Song", album="Album")
    ) == "Song {Album}"
    assert optional_braces.render(TrackMetadata(title="Song")) == "Song"


def test_optional_render_and_render_context_remain_equivalent() -> None:
    template = FilenameTemplate(
        "【{artist}】 {title}{% optional %} [{album}]{% endoptional %}"
    )
    metadata = TrackMetadata(title="曲", artist="歌手", album="專輯")

    assert template.render(metadata) == template.render_context(
        TemplateContext(metadata=metadata)
    )
    assert template.render(metadata) == "【歌手】 曲 [專輯]"


def test_filename_template_parses_once_and_reuses_saved_ast(monkeypatch) -> None:
    real_parser = template_module._parse_optional_template
    calls = 0

    def counting_parser(pattern: str):
        nonlocal calls
        calls += 1
        return real_parser(pattern)

    monkeypatch.setattr(template_module, "_parse_optional_template", counting_parser)
    template = FilenameTemplate(
        "{title}{% optional %} ({album}){% endoptional %}"
    )

    assert calls == 1
    assert template.render(TrackMetadata(title="Song", album="Album")) == (
        "Song (Album)"
    )
    assert template.render(TrackMetadata(title="Song")) == "Song"
    assert calls == 1


def test_unknown_derived_field_remains_invalid_inside_optional_segment() -> None:
    result = validate_filename_template(
        "{title}{% optional %} ({related_work}){% endoptional %}"
    )

    assert not result.is_valid
    assert result.issues[0].code == "unknown_placeholder"


def test_derived_defaults_and_immutable_model_contract() -> None:
    first = DerivedTemplateFields()
    second = DerivedTemplateFields()
    assert tuple(field.name for field in fields(first)) == EXPECTED_DERIVED_FIELDS
    assert all(getattr(first, name) is None for name in EXPECTED_DERIVED_FIELDS)
    assert first == second
    assert repr(first) == repr(second)
    assert not hasattr(first, "__dict__")
    with pytest.raises(FrozenInstanceError):
        first.version = "Cover"
    with pytest.raises(TypeError):
        DerivedTemplateFields(custom="value")


@pytest.mark.parametrize("name", EXPECTED_DERIVED_FIELDS)
@pytest.mark.parametrize("value", ["", " ", "\u3000", 1, False, {}, [], "x\x00", "x\n", "x\x7f"])
def test_derived_model_rejects_invalid_values(name: str, value) -> None:
    error_type = TypeError if not isinstance(value, str) else ValueError
    with pytest.raises(error_type, match=name):
        DerivedTemplateFields(**{name: value})


@pytest.mark.parametrize("control", [chr(code) for code in range(32)] + [chr(127)])
def test_derived_model_rejects_every_c0_control_and_del(control: str) -> None:
    with pytest.raises(ValueError, match="version"):
        DerivedTemplateFields(version="Cover" + control)


@pytest.mark.parametrize("name", EXPECTED_DERIVED_FIELDS)
def test_derived_values_preserve_unicode_spacing_and_filename_punctuation(name: str) -> None:
    value = " Cafe\u0301 燈\u200d?/: "
    derived = DerivedTemplateFields(**{name: value})
    context = TemplateContext(metadata=TrackMetadata(), derived=derived)
    assert getattr(derived, name) == value
    assert FilenameTemplate("{" + name + "}").render_context(context) == value


def test_derived_catalog_targets_typed_attributes_and_rejects_namespace_collision() -> None:
    definitions = TEMPLATE_FIELD_DEFINITIONS[16:]
    assert tuple(item.name for item in definitions) == EXPECTED_DERIVED_FIELDS
    assert all(item.source is TemplateFieldSource.DERIVED for item in definitions)
    assert all(item.attribute == item.name for item in definitions)
    assert {item.attribute for item in definitions} == {
        item.name for item in fields(DerivedTemplateFields)
    }
    with pytest.raises(ValueError, match="duplicate template field name"):
        template_module._validate_template_field_definitions((
            TemplateFieldDefinition("title", TemplateFieldSource.METADATA, "title"),
            TemplateFieldDefinition("title", TemplateFieldSource.DERIVED, "title_artist"),
        ))


@pytest.mark.parametrize("name", EXPECTED_DERIVED_FIELDS)
def test_required_derived_missing_and_legacy_render_semantics(name: str) -> None:
    pattern = "{" + name + "}"
    assert validate_filename_template(pattern).is_valid
    template = FilenameTemplate(pattern)
    with pytest.raises(MissingTemplateValueError) as error:
        template.render_context(TemplateContext(metadata=TrackMetadata()))
    assert error.value.missing_fields == (name,)
    with pytest.raises(MissingTemplateValueError) as legacy_error:
        template.render(TrackMetadata())
    assert legacy_error.value.missing_fields == (name,)


@pytest.mark.parametrize("name", EXPECTED_DERIVED_FIELDS)
def test_optional_derived_missing_uses_existing_engine(name: str) -> None:
    pattern = "{title}{% optional %} [{" + name + "}]{% endoptional %}"
    assert FilenameTemplate(pattern).render(TrackMetadata(title="Song")) == "Song"


def test_explicit_derived_context_resolves_all_fields_without_changing_artist() -> None:
    metadata = TrackMetadata(title="パメラ", artist="Canonical")
    derived = DerivedTemplateFields(
        version="Cover", performer="燈", media_type="Official Live Video?",
        title_artist="トゲナシトゲアリ",
    )
    template = FilenameTemplate("{artist}|{title}|{version}|{performer}|{media_type}|{title_artist}")
    assert template.render_context(TemplateContext(metadata, derived)) == (
        "Canonical|パメラ|Cover|燈|Official Live Video?|トゲナシトゲアリ"
    )
    assert metadata.artist == "Canonical"
    assert DerivedTemplateFields(media_type="Official Live Video").version is None


@pytest.mark.parametrize("performer,version,expected", [
    ("燈", "Cover", "パメラ [燈 - Cover]"),
    ("燈", None, "パメラ"),
    (None, "Cover", "パメラ"),
    (None, None, "パメラ"),
])
def test_multifield_derived_optional_keeps_all_or_nothing(performer, version, expected) -> None:
    template = FilenameTemplate("{title}{% optional %} [{performer} - {version}]{% endoptional %}")
    context = TemplateContext(TrackMetadata(title="パメラ"), DerivedTemplateFields(
        performer=performer, version=version,
    ))
    assert template.render_context(context) == expected


def test_explicit_version_and_performer_optional_examples() -> None:
    context = TemplateContext(
        TrackMetadata(title="パメラ"),
        DerivedTemplateFields(version="Cover", performer="燈"),
    )
    assert FilenameTemplate("{title} ({version})").render_context(context) == "パメラ (Cover)"
    assert FilenameTemplate(
        "{title}{% optional %} covered by {performer}{% endoptional %}"
    ).render_context(context) == "パメラ covered by 燈"

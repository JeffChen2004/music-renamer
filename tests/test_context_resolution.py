from dataclasses import FrozenInstanceError, replace

import pytest

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    DerivedFieldTrace,
    DerivedTemplateFields,
    FilenameTemplate,
    IdentityMetadataNormalizer,
    IdentityTemplateContextResolver,
    MetadataNormalizationPipeline,
    MetadataResolution,
    MetadataTransformation,
    TemplateContext,
    TemplateContextResolution,
    TemplateContextResolver,
    TitleCleanupNormalizer,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TrackMetadata,
)


def trace(**changes):
    values = dict(
        field_name="version", value="Cover", rule_id="version-suffix-v1",
        extraction_kind="version_suffix", source_field="title",
        source_value="偽りの理 (Cover)",
    )
    values.update(changes)
    return DerivedFieldTrace(**values)


def wrap(derived=None, traces=()):
    metadata = TrackMetadata(title="偽りの理", artist="燈")
    resolution = MetadataResolution(metadata, metadata)
    context = TemplateContext(metadata, derived or DerivedTemplateFields())
    return TemplateContextResolution(resolution, context, traces)


def test_trace_preserves_unicode_whitespace_and_deterministic_value_semantics():
    first = trace(value=" 燈 e\u0301 ", source_value="【公式】燈「歌」")
    second = trace(value=" 燈 e\u0301 ", source_value="【公式】燈「歌」")
    assert first == second
    assert repr(first) == repr(second)
    assert hash(first) == hash(second)
    assert first.value == " 燈 e\u0301 "
    assert first.source_value == "【公式】燈「歌」"
    with pytest.raises(FrozenInstanceError):
        first.value = "Changed"


@pytest.mark.parametrize("name", ["", " ", "title", "artist", "album", "custom"])
def test_trace_rejects_unregistered_or_non_derived_field(name):
    with pytest.raises(ValueError):
        trace(field_name=name)


@pytest.mark.parametrize("value", ["", " ", "\t", "a\n", "a\x00", "a\x7f"])
def test_trace_reuses_derived_value_invariants(value):
    with pytest.raises(ValueError):
        trace(value=value)


@pytest.mark.parametrize("name", [
    "field_name", "value", "rule_id", "extraction_kind", "source_field", "source_value",
])
@pytest.mark.parametrize("value", [None, 123])
def test_trace_rejects_non_string_fields(name, value):
    with pytest.raises(TypeError):
        trace(**{name: value})


@pytest.mark.parametrize("name", ["rule_id", "extraction_kind", "source_value"])
@pytest.mark.parametrize("value", ["", " \t"])
def test_trace_requires_nonempty_descriptive_text(name, value):
    with pytest.raises(ValueError):
        trace(**{name: value})


@pytest.mark.parametrize("source", ["", "artist", "album", "Title"])
def test_trace_only_reads_title(source):
    with pytest.raises(ValueError):
        trace(source_field=source)


@pytest.mark.parametrize("name", ["version", "performer", "media_type", "title_artist"])
def test_each_registered_derived_field_can_have_evidence(name):
    result = wrap(DerivedTemplateFields(**{name: "燈"}), (trace(field_name=name, value="燈"),))
    assert getattr(result.context.derived, name) == "燈"


def test_identity_wrapper_is_frozen_and_keeps_exact_metadata_reference():
    result = wrap()
    assert result.context.metadata is result.metadata_resolution.effective_metadata
    assert result.traces == ()
    with pytest.raises(FrozenInstanceError):
        result.traces = (trace(),)


def test_equal_but_distinct_metadata_is_rejected():
    result = wrap()
    duplicate = replace(result.context.metadata)
    assert duplicate == result.context.metadata
    assert duplicate is not result.context.metadata
    with pytest.raises(ValueError):
        TemplateContextResolution(result.metadata_resolution, TemplateContext(duplicate))


@pytest.mark.parametrize("changes", [
    {"metadata_resolution": None}, {"context": None},
    {"traces": []}, {"traces": ({},)},
])
def test_wrapper_rejects_wrong_contract_types(changes):
    result = wrap()
    with pytest.raises(TypeError):
        replace(result, **changes)


def test_multiple_fields_and_equal_value_traces_preserve_producer_order():
    traces = (
        trace(field_name="performer", value="燈", rule_id="z-first"),
        trace(rule_id="second"), trace(rule_id="a-last"),
    )
    result = wrap(DerivedTemplateFields(version="Cover", performer="燈"), traces)
    assert result.traces is traces
    assert tuple(t.rule_id for t in result.traces) == ("z-first", "second", "a-last")


@pytest.mark.parametrize("values,traces", [
    (DerivedTemplateFields(version="Live"), (trace(),)),
    (DerivedTemplateFields(), (trace(),)),
    (DerivedTemplateFields(version="Cover"), ()),
    (DerivedTemplateFields(version="Cover"), (trace(), trace(value="Live"))),
    (DerivedTemplateFields(version="Cover", performer="燈"), (trace(),)),
])
def test_wrapper_rejects_mismatch_or_missing_evidence(values, traces):
    with pytest.raises(ValueError):
        wrap(values, traces)


@pytest.mark.parametrize("normalizers", [
    (),
    (ArtistAliasNormalizer((ArtistAliasRule("Channel", "燈"),)),),
    (TitleCleanupNormalizer((TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "【公式】"),)),),
    (
        ArtistAliasNormalizer((ArtistAliasRule("Channel", "燈"),)),
        TitleCleanupNormalizer((TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "【公式】"),)),
    ),
])
def test_identity_resolver_preserves_normalization_objects(normalizers):
    metadata = TrackMetadata(title="【公式】偽りの理", artist="Channel")
    resolution = (
        MetadataNormalizationPipeline(normalizers).resolve(metadata)
        if normalizers else IdentityMetadataNormalizer().resolve(metadata)
    )
    resolver: TemplateContextResolver = IdentityTemplateContextResolver()
    result = resolver.resolve(resolution)
    assert result.metadata_resolution is resolution
    assert result.metadata_resolution.raw_metadata is metadata
    assert result.context.metadata is resolution.effective_metadata
    assert result.metadata_resolution.transformations is resolution.transformations
    assert result.context.derived == DerivedTemplateFields()
    assert result.traces == ()


def test_identity_resolver_rejects_non_resolution():
    with pytest.raises(TypeError):
        IdentityTemplateContextResolver().resolve(TrackMetadata(title="Song"))


def test_source_snapshot_is_not_reconstructed_from_raw_or_final_title():
    raw = TrackMetadata(title="【公式】偽りの理 (Cover)")
    final = replace(raw, title="偽りの理")
    changes = (
        MetadataTransformation("title", raw.title, "偽りの理 (Cover)", "title_remove_prefix"),
        MetadataTransformation("title", "偽りの理 (Cover)", final.title, "fixture_title_change"),
    )
    metadata_resolution = MetadataResolution(raw, final, changes)
    result = TemplateContextResolution(
        metadata_resolution, TemplateContext(final, DerivedTemplateFields(version="Cover")),
        (trace(),),
    )
    assert result.traces[0].source_value == "偽りの理 (Cover)"
    assert result.metadata_resolution.transformations is changes
    assert FilenameTemplate(
        "{title}{% optional %} ({version}){% endoptional %}"
    ).render_context(result.context) == "偽りの理 (Cover)"


def test_identity_context_still_skips_missing_optional_derived_value():
    result = IdentityTemplateContextResolver().resolve(wrap().metadata_resolution)
    assert FilenameTemplate(
        "{title}{% optional %} ({version}){% endoptional %}"
    ).render_context(result.context) == "偽りの理"

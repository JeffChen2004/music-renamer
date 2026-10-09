"""Opt-in exact Cover grammar, provenance, and formal dry-run planning."""

from dataclasses import FrozenInstanceError, dataclass

import pytest

import music_renamer_core as core
from music_renamer_core import (
    ArtistAliasNormalizer, ArtistAliasRule, DerivedTemplateFields,
    DerivedValueProposal, ExactCoverSuffixRule, ExtractionError,
    ExtractionProposal, FilenameTemplate, JapaneseQuotedTitleRule,
    MetadataNormalizationPipeline, MetadataResolution, RenamePlanner,
    RenameStatus, RuleBasedTemplateContextResolver, TitleCleanupNormalizer,
    TitleCleanupRule, TitleCleanupRuleKind, TitleSlashArtistRule, TrackMetadata,
    preflight,
)


RULE_ID = "builtin.exact_cover_suffix"


def resolve(title, rules=None):
    raw = TrackMetadata(title=title, artist="Uploader", album="Album")
    initial = MetadataResolution(raw, raw)
    rules = (ExactCoverSuffixRule(RULE_ID),) if rules is None else rules
    return raw, initial, RuleBasedTemplateContextResolver(rules).resolve(initial)


@pytest.mark.parametrize("title", [
    "Song", "君の神様になりたい。", "【曲】 e\u0301・☆!?", " Song",
    "Song (Acoustic)", "Song (Cover) remix",
])
def test_exact_capture_and_provenance(title):
    source = title + " (Cover)"
    proposal = ExactCoverSuffixRule(RULE_ID).propose(source)
    assert proposal == ExtractionProposal(
        RULE_ID, "exact_cover_suffix", source, title,
        (DerivedValueProposal("version", "Cover"),),
    )
    raw, initial, result = resolve(source)
    assert result.metadata_resolution.raw_metadata is raw
    assert raw.title == source
    assert initial.effective_metadata is raw
    assert result.context.metadata.title == title
    assert result.context.metadata.artist == raw.artist
    assert result.context.metadata.album == raw.album
    assert result.context.derived == DerivedTemplateFields(version="Cover")
    change, = result.metadata_resolution.transformations
    assert (change.field, change.before, change.after, change.kind, change.rule_key) == (
        "title", source, title, "title_extraction", RULE_ID,
    )
    trace, = result.traces
    assert (trace.field_name, trace.value, trace.rule_id, trace.extraction_kind,
            trace.source_field, trace.source_value) == (
        "version", "Cover", RULE_ID, "exact_cover_suffix", "title", source,
    )


@pytest.mark.parametrize("source", [
    "Song (COVER)", "Song (cover)", "Song【Cover】", "Song （Cover）",
    "Song(Cover)", "Song  (Cover)", "Song\u3000 (Cover)",
    "Song\u00a0(Cover)", "Song (Cover) ", "Song (Cover) Live",
    "Song (Cover) (Cover)", "Song (Cover) (Cover) (Cover)",
    "(Cover) (Cover)", "Song (Live)", "Song (Cover) remix",
    "Song (Some note)", "Song", "Song cover ver.", "(Cover)", "",
])
def test_structural_no_match_keeps_effective_title(source):
    assert ExactCoverSuffixRule(RULE_ID).propose(source) is None
    raw, initial, result = resolve(source)
    assert result.metadata_resolution is initial
    assert result.context.metadata is raw
    assert result.context.derived == DerivedTemplateFields()
    assert result.traces == ()


@pytest.mark.parametrize("source", [" (Cover)", "  (Cover)", "\u3000 (Cover)"])
def test_empty_or_blank_capture_is_structured_error(source):
    with pytest.raises(ExtractionError) as caught:
        ExactCoverSuffixRule(RULE_ID).propose(source)
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.rule_ids == (RULE_ID,)
    with pytest.raises(ExtractionError) as caught:
        resolve(source)
    assert caught.value.rule_ids == (RULE_ID,)


@pytest.mark.parametrize("control", [chr(value) for value in (*range(32), 127)])
def test_all_forbidden_capture_controls_are_rejected(control):
    with pytest.raises(ExtractionError) as caught:
        resolve("Song" + control + " (Cover)")
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.rule_ids == (RULE_ID,)


@pytest.mark.parametrize("value", [None, 123, [], b"Song (Cover)"])
def test_non_string_input_rejected(value):
    with pytest.raises(ExtractionError) as caught:
        ExactCoverSuffixRule(RULE_ID).propose(value)
    assert caught.value.rule_ids == (RULE_ID,)


@pytest.mark.parametrize("rule_id", [None, 123, "", " \t"])
def test_invalid_rule_ids_rejected(rule_id):
    with pytest.raises(ExtractionError) as caught:
        ExactCoverSuffixRule(rule_id)
    assert caught.value.code == "invalid_extraction_rule"


def test_public_export_required_identifier_and_immutable_rule():
    assert "ExactCoverSuffixRule" in core.__all__
    assert core.ExactCoverSuffixRule is ExactCoverSuffixRule
    with pytest.raises(TypeError):
        ExactCoverSuffixRule()
    rule = ExactCoverSuffixRule(RULE_ID)
    assert rule == ExactCoverSuffixRule(RULE_ID)
    with pytest.raises(FrozenInstanceError):
        rule.rule_id = "changed"
    with pytest.raises(ExtractionError):
        RuleBasedTemplateContextResolver((rule, rule))


@pytest.mark.parametrize("rules", [(), (
    JapaneseQuotedTitleRule("quote"), TitleSlashArtistRule("slash"),
)])
def test_not_opted_in_preserves_existing_cover_behavior(rules):
    raw, initial, result = resolve("Song (Cover)", rules)
    assert result.metadata_resolution is initial
    assert result.context.metadata is raw
    assert result.context.derived == DerivedTemplateFields()


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("source,title,derived", [
    ("Song (Cover)", "Song", DerivedTemplateFields(version="Cover")),
    ("Artist「Song」", "Song", DerivedTemplateFields(title_artist="Artist")),
    ("Song ⧸ Artist", "Song", DerivedTemplateFields(title_artist="Artist")),
    ("Artist「Song (Cover)」", "Song (Cover)", DerivedTemplateFields(title_artist="Artist")),
])
def test_coexisting_rules_and_order_preserve_independent_results(reverse, source, title, derived):
    rules = (ExactCoverSuffixRule(RULE_ID), JapaneseQuotedTitleRule("quote"), TitleSlashArtistRule("slash"))
    _, _, result = resolve(source, rules[::-1] if reverse else rules)
    assert result.context.metadata.title == title
    assert result.context.derived == derived


@dataclass(frozen=True, slots=True)
class StaticRule:
    rule_id: str
    title: str | None = None
    version: str = "Cover"

    def propose(self, source_title):
        return ExtractionProposal(
            self.rule_id, "fixture", source_title, self.title,
            (DerivedValueProposal("version", self.version),),
        )


@pytest.mark.parametrize("reverse", [False, True])
def test_equal_proposals_merge_without_priority(reverse):
    rules = (ExactCoverSuffixRule(RULE_ID), StaticRule("same", "Song"))
    _, _, result = resolve("Song (Cover)", rules[::-1] if reverse else rules)
    assert result.context.metadata.title == "Song"
    assert result.context.derived.version == "Cover"
    assert tuple(trace.rule_id for trace in result.traces) == tuple(rule.rule_id for rule in (rules[::-1] if reverse else rules))
    assert result.metadata_resolution.transformations[0].rule_key is None


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("other,code", [
    (StaticRule("different-title", "Other"), "conflicting_extracted_title"),
    (StaticRule("different-version", "Song", "Live"), "conflicting_derived_field"),
    (TitleSlashArtistRule("slash"), "conflicting_extracted_title"),
])
def test_conflicts_reject_in_both_orders(reverse, other, code):
    rules = (ExactCoverSuffixRule(RULE_ID), other)
    source = "Song ⧸ Artist (Cover)" if isinstance(other, TitleSlashArtistRule) else "Song (Cover)"
    with pytest.raises(ExtractionError) as caught:
        resolve(source, rules[::-1] if reverse else rules)
    assert caught.value.code == code
    assert set(caught.value.rule_ids) == {RULE_ID, other.rule_id}


def test_cleanup_removed_marker_is_not_recovered_from_raw():
    raw = TrackMetadata(title="Song (Cover)", artist="Uploader")
    cleaned = TitleCleanupNormalizer((TitleCleanupRule(
        TitleCleanupRuleKind.REMOVE_SUFFIX, " (Cover)",
    ),)).resolve(raw)
    result = RuleBasedTemplateContextResolver((ExactCoverSuffixRule(RULE_ID),)).resolve(cleaned)
    assert result.metadata_resolution is cleaned
    assert raw.title == "Song (Cover)"
    assert result.context.metadata.title == "Song"
    assert result.context.derived.version is None
    assert result.traces == ()


@pytest.mark.parametrize("template,expected", [
    ("{title} [{version}]", "Song [Cover]"),
    ("{title}{% optional %} ({version}){% endoptional %}", "Song (Cover)"),
])
def test_template_uses_the_resolved_version(template, expected):
    _, _, result = resolve("Song (Cover)")
    assert FilenameTemplate(template).render_context(result.context) == expected


class Reader:
    def __init__(self, metadata):
        self.metadata = metadata

    def read(self, path):
        return self.metadata[path.name]


def plan(tmp_path, metadata, template="{artist} - {title} ({version})", *, normalizer=None, rules=None):
    paths = []
    for name in metadata:
        source = tmp_path / name
        source.write_bytes(b"unchanged test payload")
        paths.append(source)
    resolver = RuleBasedTemplateContextResolver((ExactCoverSuffixRule(RULE_ID),) if rules is None else rules)
    return RenamePlanner(template, reader=Reader(metadata), normalizer=normalizer,
                         context_resolver=resolver).plan(paths)


@pytest.mark.parametrize("suffix", [".opus", ".m4a", ".OPUS", ".M4A"])
def test_formal_planner_version_extension_raw_and_alias_preservation(tmp_path, suffix):
    raw = TrackMetadata(title="君の神様になりたい。 (Cover)", artist="Uploader", album="Album")
    normalizer = ArtistAliasNormalizer((ArtistAliasRule("Uploader", "Canonical"),))
    item, = plan(tmp_path, {"source" + suffix: raw}, normalizer=normalizer).items
    assert item.status is RenameStatus.READY
    assert item.destination_path.name == "Canonical - 君の神様になりたい。 (Cover)" + suffix
    assert item.metadata is raw
    assert raw.artist == "Uploader" and raw.title.endswith(" (Cover)")
    assert item.effective_metadata.artist == "Canonical"
    assert item.effective_metadata.album == "Album"
    assert item.context_resolution.context.derived == DerivedTemplateFields(version="Cover")
    assert item.source_path.read_bytes() == b"unchanged test payload"
    assert not item.destination_path.exists()


@pytest.mark.parametrize("title,template,expected,status", [
    ("Song (Cover)", "{title}{% optional %} [{version}]{% endoptional %}", "Song [Cover].opus", RenameStatus.READY),
    ("Song", "{title}{% optional %} [{version}]{% endoptional %}", "Song.opus", RenameStatus.READY),
    ("Song", "{title} [{version}]", None, RenameStatus.ERROR),
])
def test_planner_optional_and_required_version(tmp_path, title, template, expected, status):
    item, = plan(tmp_path, {"source.opus": TrackMetadata(title=title)}, template).items
    assert item.status is status
    assert (item.destination_path.name if item.destination_path else None) == expected
    if status is RenameStatus.ERROR:
        assert "version" in item.errors[0]
        assert item.issues[0].code == "filename_generation_failed"


def test_planner_cleanup_order_and_effective_trace(tmp_path):
    raw = TrackMetadata(title="intro Song (Cover)", artist="Uploader")
    normalizer = MetadataNormalizationPipeline((TitleCleanupNormalizer((TitleCleanupRule(
        TitleCleanupRuleKind.REMOVE_PREFIX, "intro ",
    ),)),))
    item, = plan(tmp_path, {"source.opus": raw}, normalizer=normalizer).items
    assert item.destination_path.name == "Uploader - Song (Cover).opus"
    assert item.context_resolution.traces[0].source_value == "Song (Cover)"
    assert [entry.kind for entry in item.transformations] == ["title_remove_prefix", "title_extraction"]


def test_planner_required_version_remains_missing_after_suffix_cleanup(tmp_path):
    raw = TrackMetadata(title="Song (Cover)", artist="Uploader")
    normalizer = TitleCleanupNormalizer((TitleCleanupRule(
        TitleCleanupRuleKind.REMOVE_SUFFIX, " (Cover)",
    ),))
    item, = plan(tmp_path, {"source.opus": raw}, normalizer=normalizer).items
    assert item.status is RenameStatus.ERROR
    assert item.destination_path is None
    assert "version" in item.errors[0]
    assert item.metadata is raw
    assert item.effective_metadata.title == "Song"
    assert item.context_resolution.context.derived.version is None
    assert item.context_resolution.traces == ()
    assert [entry.kind for entry in item.transformations] == ["title_remove_suffix"]


def test_planner_default_has_no_implicit_cover_rule(tmp_path):
    raw = TrackMetadata(title="Song (Cover)", artist="Uploader")
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    item, = RenamePlanner(reader=Reader({source.name: raw})).plan([source]).items
    assert item.destination_path.name == "Uploader - Song (Cover).opus"
    assert item.effective_metadata is raw
    assert item.transformations == ()
    assert item.context_resolution.context.derived == DerivedTemplateFields()


def test_planner_sanitization_retains_semantic_values(tmp_path):
    raw = TrackMetadata(title="Song? (Cover)", artist="Uploader")
    item, = plan(tmp_path, {"source.opus": raw}).items
    assert item.status is RenameStatus.WARNING
    assert item.destination_path.name == "Uploader - Song_ (Cover).opus"
    assert item.effective_metadata.title == "Song?"
    assert item.context_resolution.context.derived.version == "Cover"
    assert item.warnings == ("Filename was adjusted for Windows compatibility",)


def test_planner_collision_and_preflight_remain_batch_rejections(tmp_path):
    metadata = {"a.opus": TrackMetadata(title="Song (Cover)"), "b.opus": TrackMetadata(title="Song")}
    result = plan(tmp_path, metadata, "{title}")
    assert not result.is_safe
    assert not preflight(result).is_valid
    for item in result.items:
        assert item.status is RenameStatus.ERROR
        assert any(issue.code == "duplicate_destination" for issue in item.issues)
        assert item.source_path.exists()
    assert not (tmp_path / "Song.opus").exists()


def test_planner_existing_destination_is_not_overwritten(tmp_path):
    destination = tmp_path / "Song.opus"
    destination.write_bytes(b"unrelated")
    result = plan(tmp_path, {"source.opus": TrackMetadata(title="Song (Cover)")}, "{title}")
    item, = result.items
    assert item.status is RenameStatus.ERROR
    assert not preflight(result).is_valid
    assert destination.read_bytes() == b"unrelated"


@pytest.mark.parametrize("source,rules,code", [
    (" (Cover)", (ExactCoverSuffixRule(RULE_ID),), "invalid_extraction_proposal"),
    ("Song ⧸ Artist (Cover)", (ExactCoverSuffixRule(RULE_ID), TitleSlashArtistRule("slash")), "conflicting_extracted_title"),
])
def test_planner_invalid_or_conflicting_extraction_has_no_destination(tmp_path, source, rules, code):
    result = plan(tmp_path, {"source.opus": TrackMetadata(title=source)}, "{title}", rules=rules)
    item, = result.items
    assert item.status is RenameStatus.ERROR
    assert item.destination_path is None
    assert item.issues[0].code == code
    assert not preflight(result).is_valid

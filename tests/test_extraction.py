from dataclasses import FrozenInstanceError, dataclass, replace

import pytest

from music_renamer_core import (
    ArtistAliasNormalizer, ArtistAliasRule, DerivedTemplateFields,
    DerivedValueProposal, ExtractionError, ExtractionProposal,
    IdentityTemplateContextResolver, MetadataNormalizationPipeline,
    MetadataResolution, RuleBasedTemplateContextResolver, TitleCleanupNormalizer,
    TitleCleanupRule, TitleCleanupRuleKind, TitleExtractionRule, TrackMetadata,
)


@dataclass(frozen=True, slots=True)
class StaticRule:
    rule_id: str = "rule-a"
    title: str | None = None
    derived: tuple[DerivedValueProposal, ...] = ()
    extraction_kind: str = "fixture"
    no_match: bool = False

    def propose(self, source_title: str) -> ExtractionProposal | None:
        if self.no_match:
            return None
        return ExtractionProposal(
            self.rule_id, self.extraction_kind, source_title, self.title, self.derived,
        )


def resolution(title="Original"):
    metadata = TrackMetadata(title=title, artist="Channel")
    return MetadataResolution(metadata, metadata)


def run(*rules, source=None):
    return RuleBasedTemplateContextResolver(tuple(rules)).resolve(source or resolution())


def test_models_and_resolver_are_frozen_and_deterministic():
    value = DerivedValueProposal("version", " Cover e\u0301 ")
    proposal = ExtractionProposal("rule-a", "fixture", "Original", " 新曲 e\u0301 ", (value,))
    assert proposal == replace(proposal)
    assert repr(proposal) == repr(replace(proposal))
    assert hash(proposal) == hash(replace(proposal))
    assert proposal.title == " 新曲 e\u0301 "
    assert proposal.derived[0].value == " Cover e\u0301 "
    for item, attribute in ((value, "value"), (proposal, "title"), (StaticRule(), "title"), (RuleBasedTemplateContextResolver(), "rules")):
        with pytest.raises(FrozenInstanceError):
            setattr(item, attribute, None)


@pytest.mark.parametrize("field", ["title", "artist", "future", "", " "])
def test_derived_target_must_be_registered(field):
    with pytest.raises(ExtractionError) as caught:
        DerivedValueProposal(field, "Cover")
    assert caught.value.code == "invalid_extraction_proposal"


@pytest.mark.parametrize("value", [None, 123, "", " ", "a\n", "a\x00", "a\x7f"])
def test_invalid_derived_value_rejected(value):
    with pytest.raises(ExtractionError) as caught:
        DerivedValueProposal("version", value)
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.field_name == "version"


@pytest.mark.parametrize("name", ["rule_id", "extraction_kind", "source_value"])
@pytest.mark.parametrize("value", [None, 123, "", " \t"])
def test_proposal_requires_nonempty_text(name, value):
    args = dict(rule_id="rule-a", extraction_kind="fixture", source_value="Original")
    args[name] = value
    with pytest.raises(ExtractionError) as caught:
        ExtractionProposal(**args)
    assert caught.value.code == "invalid_extraction_proposal"


@pytest.mark.parametrize("title", [123, "", " ", "a\n", "a\x7f"])
def test_invalid_proposed_title_rejected(title):
    with pytest.raises(ExtractionError) as caught:
        ExtractionProposal("rule-a", "fixture", "Original", title)
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.rule_ids == ("rule-a",)


@pytest.mark.parametrize("derived", [[], ({},), ("version",)])
def test_proposal_requires_typed_immutable_targets(derived):
    with pytest.raises(ExtractionError) as caught:
        ExtractionProposal("rule-a", "fixture", "Original", derived=derived)
    assert caught.value.code == "invalid_extraction_proposal"


@pytest.mark.parametrize("second", ["Cover", "Live"])
def test_duplicate_target_within_one_proposal_always_rejected(second):
    with pytest.raises(ExtractionError) as caught:
        ExtractionProposal("rule-a", "fixture", "Original", derived=(
            DerivedValueProposal("version", "Cover"), DerivedValueProposal("version", second),
        ))
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.field_name == "version"


@pytest.mark.parametrize("rules", [
    [], (object(),), (StaticRule(""),), (StaticRule(" "),),
    (StaticRule("same"), StaticRule("same")), (StaticRule(123),),
])
def test_invalid_rule_configuration(rules):
    with pytest.raises(ExtractionError) as caught:
        RuleBasedTemplateContextResolver(rules)
    assert caught.value.code == "invalid_extraction_rule"


def test_mutable_nested_and_untyped_rule_config_rejected():
    @dataclass
    class MutableRule:
        rule_id: str = "mutable"
        def propose(self, source):
            return None

    @dataclass(frozen=True)
    class NestedMutableRule:
        rule_id: str = "nested"
        config: object = None
        def propose(self, source):
            return None

    for rule in (MutableRule(), NestedMutableRule([]), NestedMutableRule({}), NestedMutableRule(object())):
        with pytest.raises(ExtractionError) as caught:
            RuleBasedTemplateContextResolver((rule,))
        assert caught.value.code == "invalid_extraction_rule"


@pytest.mark.parametrize("rules", [(), (StaticRule(no_match=True),), (StaticRule(),), (StaticRule(title="Original"),)])
def test_empty_no_match_and_noop_are_identity(rules):
    source = resolution()
    result = RuleBasedTemplateContextResolver(rules).resolve(source)
    assert result == IdentityTemplateContextResolver().resolve(source)
    assert result.metadata_resolution is source
    assert result.context.metadata is source.effective_metadata
    assert result.context.derived == DerivedTemplateFields()
    assert result.traces == ()


@pytest.mark.parametrize("title", [None, "", " "])
def test_missing_title_skips_rules(monkeypatch, title):
    def unexpected(self, source):
        pytest.fail("Missing title must not invoke rules")
    monkeypatch.setattr(StaticRule, "propose", unexpected)
    source = resolution(title)
    assert run(StaticRule(), source=source).metadata_resolution is source


def test_fixed_source_and_declaration_order(monkeypatch):
    calls = []
    original = StaticRule.propose
    def spy(self, source):
        calls.append((self.rule_id, source))
        return original(self, source)
    monkeypatch.setattr(StaticRule, "propose", spy)
    rules = (StaticRule("z-first", title="New"), StaticRule("a-second", title="New"))
    resolver: TitleExtractionRule = rules[0]
    assert resolver.rule_id == "z-first"
    result = run(*rules)
    assert calls == [("z-first", "Original"), ("a-second", "Original")]
    assert result.context.metadata.title == "New"
    assert len(result.metadata_resolution.transformations) == 1
    change = result.metadata_resolution.transformations[0]
    assert (change.before, change.after, change.kind, change.rule_key) == ("Original", "New", "title_extraction", None)


def test_single_unicode_title_proposal_preserves_raw_and_other_fields():
    source = resolution()
    result = run(StaticRule(title=" 偽りの理 "), source=source)
    assert result.context.metadata.title == " 偽りの理 "
    assert result.context.metadata.artist == "Channel"
    assert source.effective_metadata.title == "Original"
    assert result.metadata_resolution.raw_metadata is source.raw_metadata
    assert result.context.metadata is result.metadata_resolution.effective_metadata
    assert result.metadata_resolution.transformations[-1].rule_key == "rule-a"


@pytest.mark.parametrize("reverse", [False, True])
def test_title_conflict_is_structured_and_never_priority(reverse):
    rules = (StaticRule("a", title="Ether"), StaticRule("b", title="Ether (Live)"))
    if reverse:
        rules = rules[::-1]
    source = resolution()
    with pytest.raises(ExtractionError) as caught:
        run(*rules, source=source)
    assert caught.value.code == "conflicting_extracted_title"
    assert caught.value.field_name == "title"
    assert caught.value.rule_ids == tuple(rule.rule_id for rule in rules)
    assert source == resolution()


def test_title_and_derived_from_independent_rules_and_fixed_target_order():
    source = resolution()
    result = run(
        StaticRule("title", title="Song"),
        StaticRule("derived", derived=(DerivedValueProposal("title_artist", "Ave Mujica"), DerivedValueProposal("media_type", "MV"))),
        source=source,
    )
    assert result.context.metadata.title == "Song"
    assert result.context.derived.title_artist == "Ave Mujica"
    assert result.context.derived.media_type == "MV"
    assert [t.field_name for t in result.traces] == ["media_type", "title_artist"]
    assert all((t.rule_id, t.extraction_kind, t.source_field, t.source_value) == ("derived", "fixture", "title", "Original") for t in result.traces)


def test_single_rule_title_and_multiple_derived_values():
    result = run(StaticRule(title="歌", derived=(DerivedValueProposal("performer", "燈"), DerivedValueProposal("version", "Cover"))))
    assert result.context.metadata.title == "歌"
    assert result.context.derived == DerivedTemplateFields(version="Cover", performer="燈")
    assert [t.field_name for t in result.traces] == ["version", "performer"]


def test_same_value_merges_and_retains_all_traces_in_rule_order():
    result = run(
        StaticRule("z", derived=(DerivedValueProposal("version", "Cover"),)),
        StaticRule("a", derived=(DerivedValueProposal("version", "Cover"),)),
    )
    assert result.context.derived.version == "Cover"
    assert [t.rule_id for t in result.traces] == ["z", "a"]
    assert result.context.metadata.title == "Original"
    assert result.metadata_resolution.transformations == ()


@pytest.mark.parametrize("reverse", [False, True])
def test_derived_conflict_rejects_entire_resolution_including_valid_title(reverse):
    source = resolution()
    rules = (StaticRule("a", title="New", derived=(DerivedValueProposal("version", "Cover"),)), StaticRule("b", derived=(DerivedValueProposal("version", "Acoustic"),)))
    if reverse:
        rules = rules[::-1]
    with pytest.raises(ExtractionError) as caught:
        run(*rules, source=source)
    assert caught.value.code == "conflicting_derived_field"
    assert caught.value.field_name == "version"
    assert caught.value.rule_ids == tuple(rule.rule_id for rule in rules)
    assert source == resolution()
    assert source.transformations == ()


@pytest.mark.parametrize("invalid", ["type", "source", "attribution", "exception", "whitespace"])
def test_invalid_rule_output_is_structured_with_rule_attribution(monkeypatch, invalid):
    def bad(self, source):
        if invalid == "type":
            return {}
        if invalid == "exception":
            raise RuntimeError("rule error")
        if invalid == "whitespace":
            return ExtractionProposal(self.rule_id, "fixture", source, " ")
        return ExtractionProposal("wrong" if invalid == "attribution" else self.rule_id, "fixture", "wrong" if invalid == "source" else source)
    monkeypatch.setattr(StaticRule, "propose", bad)
    with pytest.raises(ExtractionError) as caught:
        run(StaticRule())
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.rule_ids == ("rule-a",)
    assert caught.value.__cause__ is not None


def test_alias_cleanup_and_extraction_preserve_normalization_order():
    raw = TrackMetadata(title="【Official Music Video】Artist「Song」", artist="Channel")
    normalized = MetadataNormalizationPipeline((
        ArtistAliasNormalizer((ArtistAliasRule("Channel", "Canonical"),)),
        TitleCleanupNormalizer((TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "【Official Music Video】"),)),
    )).resolve(raw)
    result = run(StaticRule(title="Song", derived=(DerivedValueProposal("title_artist", "Artist"),)), source=normalized)
    assert result.metadata_resolution.raw_metadata is raw
    assert raw.title == "【Official Music Video】Artist「Song」"
    assert normalized.effective_metadata.title == "Artist「Song」"
    assert result.context.metadata.artist == "Canonical"
    assert result.metadata_resolution.transformations[:-1] == normalized.transformations
    assert all(a is b for a, b in zip(result.metadata_resolution.transformations, normalized.transformations))
    assert result.metadata_resolution.transformations[-1].kind == "title_extraction"
    assert result.traces[0].source_value == "Artist「Song」"


def test_noop_title_still_produces_derived_values_without_transformation():
    source = resolution()
    result = run(StaticRule(title="Original", derived=(DerivedValueProposal("performer", "燈"),)), source=source)
    assert result.metadata_resolution is source
    assert result.context.derived.performer == "燈"
    assert len(result.traces) == 1


def test_invalid_later_rule_does_not_apply_an_earlier_valid_title(monkeypatch):
    original = StaticRule.propose
    def propose(self, source):
        if self.rule_id == "invalid":
            return ExtractionProposal(self.rule_id, "fixture", "wrong snapshot")
        return original(self, source)
    monkeypatch.setattr(StaticRule, "propose", propose)
    source = resolution()
    with pytest.raises(ExtractionError) as caught:
        run(StaticRule("valid", title="New"), StaticRule("invalid"), source=source)
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.rule_ids == ("invalid",)
    assert source == resolution()


def test_visually_equal_unicode_titles_conflict_without_normalization():
    with pytest.raises(ExtractionError) as caught:
        run(StaticRule("nfc", title="é"), StaticRule("nfd", title="e\u0301"))
    assert caught.value.code == "conflicting_extracted_title"


def test_visually_equal_unicode_derived_values_conflict_without_normalization():
    with pytest.raises(ExtractionError) as caught:
        run(
            StaticRule("nfc", derived=(DerivedValueProposal("performer", "é"),)),
            StaticRule("nfd", derived=(DerivedValueProposal("performer", "e\u0301"),)),
        )
    assert caught.value.code == "conflicting_derived_field"

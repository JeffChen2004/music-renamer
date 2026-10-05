from dataclasses import FrozenInstanceError

import pytest

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    DerivedTemplateFields,
    DerivedValueProposal,
    ExtractionError,
    JapaneseQuotedTitleRule,
    MetadataNormalizationPipeline,
    MetadataResolution,
    RuleBasedTemplateContextResolver,
    TitleCleanupNormalizer,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TitleSlashArtistRule,
    TrackMetadata,
    sanitize_windows_stem,
)


@pytest.mark.parametrize("source,title,artist", [
    ("トゲナシトゲアリ「偽りの理」", "偽りの理", "トゲナシトゲアリ"),
    ("Artist「Song」", "Song", "Artist"),
    ("MyGO!!!!!「Song」", "Song", "MyGO!!!!!"),
    ("Ａｒｔｉｓｔ「曲名」", "曲名", "Ａｒｔｉｓｔ"),
    (" Artist「Title 」", "Title ", " Artist"),
    ("e\u0301「曲名 e\u0301」", "曲名 e\u0301", "e\u0301"),
])
def test_quote_proposals_preserve_exact_captures(source, title, artist):
    proposal = JapaneseQuotedTitleRule("quoted-v1").propose(source)
    assert proposal.title == title
    assert proposal.derived == (DerivedValueProposal("title_artist", artist),)
    assert (proposal.rule_id, proposal.extraction_kind, proposal.source_value) == (
        "quoted-v1", "artist_quoted_title", source,
    )


@pytest.mark.parametrize("source", [
    "", "Artist - Song", "Artist『Song』", 'Artist"Song"',
    "Artist「Song", "ArtistSong」", "Artist「Song」 extra",
    "Artist「Song」 ", "Artist「A」「B」", "Artist「A「B」」",
    "Artist」Song「", "Artist「A」B」", "Artist「A「B」",
])
def test_quote_incomplete_or_ambiguous_structure_is_no_match(source):
    assert JapaneseQuotedTitleRule("quote").propose(source) is None


@pytest.mark.parametrize("source", [
    "「Song」", "Artist「」", " 「Song」", "Artist「 \t」",
    "Art\nისტ「Song」", "Artist「So\x7fng」",
])
def test_quote_structural_match_with_invalid_capture_is_not_repaired(source):
    with pytest.raises(ExtractionError) as caught:
        JapaneseQuotedTitleRule("quote").propose(source)
    assert caught.value.code == "invalid_extraction_proposal"


@pytest.mark.parametrize("source,title,artist", [
    ("名無声 ⧸ MyGO!!!!!", "名無声", "MyGO!!!!!"),
    ("Song ⧸ Artist", "Song", "Artist"),
    ("曲名 ⧸ アーティスト", "曲名", "アーティスト"),
    (" Song ⧸ Artist ", " Song", "Artist "),
    ("e\u0301 ⧸ Ａｒｔｉｓｔ", "e\u0301", "Ａｒｔｉｓｔ"),
])
def test_slash_proposals_preserve_exact_captures(source, title, artist):
    proposal = TitleSlashArtistRule("slash-v1").propose(source)
    assert proposal.title == title
    assert proposal.derived == (DerivedValueProposal("title_artist", artist),)
    assert (proposal.rule_id, proposal.extraction_kind, proposal.source_value) == (
        "slash-v1", "title_slash_artist", source,
    )


@pytest.mark.parametrize("source", [
    "", "Song/Artist", "Song ／ Artist", "Song - Artist", "Song – Artist",
    "Song — Artist", "Song | Artist", "Song⧸Artist", "Song  ⧸  Artist",
    "Song  ⧸ Artist", "Song ⧸  Artist", "Song\t⧸\tArtist",
    "Song\t ⧸ Artist", "Song ⧸ \tArtist", "Song\u3000⧸ Artist",
    "Song ⧸\u00a0Artist", "A ⧸ B ⧸ C", "A⧸B ⧸ C",
    "⧸ Artist", "Song ⧸",
])
def test_slash_exact_delimiter_and_spacing_only(source):
    assert TitleSlashArtistRule("slash").propose(source) is None


@pytest.mark.parametrize("source", [" ⧸ Artist", "Song ⧸ ", "So\x00ng ⧸ Artist", "Song ⧸ Art\x7fist"])
def test_slash_structural_match_with_invalid_capture_is_not_repaired(source):
    with pytest.raises(ExtractionError) as caught:
        TitleSlashArtistRule("slash").propose(source)
    assert caught.value.code == "invalid_extraction_proposal"


@pytest.mark.parametrize("rule_type", [JapaneseQuotedTitleRule, TitleSlashArtistRule])
@pytest.mark.parametrize("rule_id", [None, 123, "", " \t"])
def test_concrete_rule_ids_are_explicit_nonempty_text(rule_type, rule_id):
    with pytest.raises(ExtractionError) as caught:
        rule_type(rule_id)
    assert caught.value.code == "invalid_extraction_rule"


@pytest.mark.parametrize("rule_type", [JapaneseQuotedTitleRule, TitleSlashArtistRule])
def test_rule_configuration_is_frozen_deterministic_and_required(rule_type):
    with pytest.raises(TypeError):
        rule_type()
    rule = rule_type("fixed-id")
    assert rule == rule_type("fixed-id")
    assert repr(rule) == repr(rule_type("fixed-id"))
    with pytest.raises(FrozenInstanceError):
        rule.rule_id = "changed"


@pytest.mark.parametrize("rule_type", [JapaneseQuotedTitleRule, TitleSlashArtistRule])
def test_rule_rejects_non_string_source(rule_type):
    with pytest.raises(ExtractionError) as caught:
        rule_type("fixed-id").propose(None)
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.rule_ids == ("fixed-id",)


@pytest.mark.parametrize("source,title,artist,rule_id,kind", [
    ("Artist「Song」", "Song", "Artist", "quote", "artist_quoted_title"),
    ("名無声 ⧸ MyGO!!!!!", "名無声", "MyGO!!!!!", "slash", "title_slash_artist"),
])
@pytest.mark.parametrize("reverse", [False, True])
def test_rules_coexist_with_correct_final_resolution_and_provenance(source, title, artist, rule_id, kind, reverse):
    raw = TrackMetadata(title=source, artist="Uploader", album="Album")
    initial = MetadataResolution(raw, raw)
    rules = (JapaneseQuotedTitleRule("quote"), TitleSlashArtistRule("slash"))
    if reverse:
        rules = rules[::-1]
    result = RuleBasedTemplateContextResolver(rules).resolve(initial)
    assert initial.effective_metadata.title == source
    assert result.metadata_resolution.raw_metadata is raw
    assert result.context.metadata is result.metadata_resolution.effective_metadata
    assert result.context.metadata.title == title
    assert result.context.metadata.artist == "Uploader"
    assert result.context.metadata.album == "Album"
    assert result.context.derived == DerivedTemplateFields(title_artist=artist)
    assert len(result.metadata_resolution.transformations) == 1
    change = result.metadata_resolution.transformations[0]
    assert (change.kind, change.before, change.after, change.rule_key) == ("title_extraction", source, title, rule_id)
    assert len(result.traces) == 1
    trace = result.traces[0]
    assert (trace.field_name, trace.value, trace.rule_id, trace.extraction_kind, trace.source_field, trace.source_value) == (
        "title_artist", artist, rule_id, kind, "title", source,
    )


def test_concrete_rules_receive_same_source_even_after_quote_proposal(monkeypatch):
    calls = []
    quote = JapaneseQuotedTitleRule.propose
    slash = TitleSlashArtistRule.propose
    def quote_spy(self, source):
        calls.append((self.rule_id, source))
        return quote(self, source)
    def slash_spy(self, source):
        calls.append((self.rule_id, source))
        return slash(self, source)
    monkeypatch.setattr(JapaneseQuotedTitleRule, "propose", quote_spy)
    monkeypatch.setattr(TitleSlashArtistRule, "propose", slash_spy)
    raw = TrackMetadata(title="Artist「Song」")
    result = RuleBasedTemplateContextResolver((JapaneseQuotedTitleRule("quote"), TitleSlashArtistRule("slash"))).resolve(MetadataResolution(raw, raw))
    assert calls == [("quote", raw.title), ("slash", raw.title)]
    assert result.context.metadata.title == "Song"


def test_togenashi_cleanup_alias_and_extraction_remain_separate():
    raw = TrackMetadata(title="【Official Music Video】トゲナシトゲアリ「偽りの理」", artist="GIRLS BAND CRY Channel")
    normalized = MetadataNormalizationPipeline((
        ArtistAliasNormalizer((ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),)),
        TitleCleanupNormalizer((TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "【Official Music Video】"),)),
    )).resolve(raw)
    result = RuleBasedTemplateContextResolver((JapaneseQuotedTitleRule("quote"), TitleSlashArtistRule("slash"))).resolve(normalized)
    assert result.metadata_resolution.raw_metadata is raw
    assert raw.title == "【Official Music Video】トゲナシトゲアリ「偽りの理」"
    assert result.context.metadata.title == "偽りの理"
    assert result.context.metadata.artist == "TOGENASHI TOGEARI"
    assert result.context.derived.title_artist == "トゲナシトゲアリ"
    assert result.metadata_resolution.transformations[:-1] == normalized.transformations
    assert [item.kind for item in result.metadata_resolution.transformations] == ["artist_alias", "title_remove_prefix", "title_extraction"]
    assert result.traces[0].source_value == "トゲナシトゲアリ「偽りの理」"


def test_mygo_extraction_operates_before_filename_sanitization():
    raw = TrackMetadata(title="名無声 ⧸ MyGO!!!!!")
    result = RuleBasedTemplateContextResolver((TitleSlashArtistRule("slash"),)).resolve(MetadataResolution(raw, raw))
    assert result.context.metadata.title == "名無声"
    assert result.context.derived.title_artist == "MyGO!!!!!"
    assert result.traces[0].source_value == raw.title
    # Illegal filename characters stay semantic text until the naming layer.
    proposal = TitleSlashArtistRule("slash").propose("Song: Live ⧸ Artist?")
    assert proposal.title == "Song: Live"
    assert proposal.derived[0].value == "Artist?"
    assert sanitize_windows_stem(proposal.title) == "Song_ Live"


@pytest.mark.parametrize("source", [
    "Ave Mujica - Ether (Official Music Video)",
    "君の神様になりたい。 (Cover)", "パメラ covered by 燈",
])
def test_out_of_scope_patterns_are_no_match_with_identity_output(source):
    rules = (JapaneseQuotedTitleRule("quote"), TitleSlashArtistRule("slash"))
    assert all(rule.propose(source) is None for rule in rules)
    raw = TrackMetadata(title=source)
    initial = MetadataResolution(raw, raw)
    result = RuleBasedTemplateContextResolver(rules).resolve(initial)
    assert result.metadata_resolution is initial
    assert result.context.derived == DerivedTemplateFields()
    assert result.traces == ()


def test_overlapping_exact_grammars_use_existing_conflict_policy():
    raw = TrackMetadata(title="Artist「Song ⧸ Other」")
    with pytest.raises(ExtractionError) as caught:
        RuleBasedTemplateContextResolver((JapaneseQuotedTitleRule("quote"), TitleSlashArtistRule("slash"))).resolve(MetadataResolution(raw, raw))
    assert caught.value.code == "conflicting_extracted_title"
    assert caught.value.rule_ids == ("quote", "slash")


def test_invalid_capture_through_resolver_is_attributed_and_non_mutating():
    raw = TrackMetadata(title="Artist「」")
    initial = MetadataResolution(raw, raw)
    with pytest.raises(ExtractionError) as caught:
        RuleBasedTemplateContextResolver((JapaneseQuotedTitleRule("quote"),)).resolve(initial)
    assert caught.value.code == "invalid_extraction_proposal"
    assert caught.value.rule_ids == ("quote",)
    assert raw.title == "Artist「」"
    assert initial.transformations == ()

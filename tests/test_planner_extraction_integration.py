from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from music_renamer_core import (
    ArtistAliasNormalizer, ArtistAliasRule, DependencyKind,
    DerivedTemplateFields, DerivedValueProposal, ExtractionProposal,
    IdentityTemplateContextResolver, JapaneseQuotedTitleRule,
    MetadataNormalizationPipeline, MetadataResolution, RenamePlanItem,
    RenamePlanner, RenameStatus, RuleBasedTemplateContextResolver,
    TemplateContext, TemplateContextResolution, TitleCleanupNormalizer,
    TitleCleanupRule, TitleCleanupRuleKind, TitleSlashArtistRule,
    TrackMetadata, capture_file_identity, preflight,
)


class Reader:
    def __init__(self, values):
        self.values = values

    def read(self, path):
        return self.values[Path(path).name]


def files(tmp_path, values):
    paths = []
    for name in values:
        path = tmp_path / name
        path.write_bytes(name.encode())
        paths.append(path)
    return paths


def concrete():
    return RuleBasedTemplateContextResolver((
        JapaneseQuotedTitleRule("quote"), TitleSlashArtistRule("slash"),
    ))


def make_plan(tmp_path, values, template="{title}", **kwargs):
    paths = files(tmp_path, values)
    return RenamePlanner(template, reader=Reader(values), **kwargs).plan(paths)


def test_default_and_explicit_identity_have_same_visible_behavior(tmp_path):
    raw = TrackMetadata(title="Artist「Song」", artist="Channel")
    paths = files(tmp_path, {"source.opus": raw})
    plans = [RenamePlanner(reader=Reader({"source.opus": raw}), **args).plan(paths) for args in ({}, {"context_resolver": IdentityTemplateContextResolver()})]
    first, second = (plan.items[0] for plan in plans)
    assert first.destination_path == second.destination_path
    assert first.status == second.status
    assert first.warnings == second.warnings
    assert first.errors == second.errors
    assert first.effective_metadata is raw
    for item in (first, second):
        assert item.context_resolution.metadata_resolution is item.resolution
        assert item.context_resolution.context.metadata is item.effective_metadata
        assert item.context_resolution.traces == ()
        assert item.transformations == ()


def test_togenashi_formal_planner_after_alias_and_cleanup(tmp_path):
    raw = TrackMetadata(title="【Official Music Video】トゲナシトゲアリ「偽りの理」", artist="GIRLS BAND CRY Channel")
    normalizer = MetadataNormalizationPipeline((
        ArtistAliasNormalizer((ArtistAliasRule(raw.artist, "TOGENASHI TOGEARI"),)),
        TitleCleanupNormalizer((TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "【Official Music Video】"),)),
    ))
    plan = make_plan(tmp_path, {"source.opus": raw}, "【{artist}】 {title}", normalizer=normalizer, context_resolver=concrete())
    item = plan.items[0]
    assert item.destination_path.name == "【TOGENASHI TOGEARI】 偽りの理.opus"
    assert item.status is RenameStatus.READY
    assert item.metadata is raw
    assert raw.title == "【Official Music Video】トゲナシトゲアリ「偽りの理」"
    assert item.effective_metadata.title == "偽りの理"
    assert item.effective_metadata.artist == "TOGENASHI TOGEARI"
    assert item.context_resolution.context.derived.title_artist == "トゲナシトゲアリ"
    assert [t.kind for t in item.transformations] == ["artist_alias", "title_remove_prefix", "title_extraction"]
    assert item.context_resolution.traces[0].source_value == "トゲナシトゲアリ「偽りの理」"
    assert item.source_identity == capture_file_identity(item.source_path)
    assert item.source_path.read_bytes() == b"source.opus"


@pytest.mark.parametrize("suffix", [".opus", ".m4a", ".OPUS"])
@pytest.mark.parametrize("template,stem", [
    ("【{artist}】 {title}", "【MyGO!!!!!】 名無声"),
    ("{title}{% optional %} [{title_artist}]{% endoptional %}", "名無声 [MyGO!!!!!]"),
])
def test_mygo_derived_rendering_and_extension_preservation(tmp_path, suffix, template, stem):
    raw = TrackMetadata(title="名無声 ⧸ MyGO!!!!!", artist="MyGO!!!!!")
    item = make_plan(tmp_path, {"source" + suffix: raw}, template, context_resolver=concrete()).items[0]
    assert item.destination_path.name == stem + suffix
    assert item.effective_metadata.title == "名無声"
    assert item.metadata is raw
    assert item.context_resolution.context.derived.title_artist == "MyGO!!!!!"


@dataclass(frozen=True, slots=True)
class FakeRule:
    rule_id: str
    title: str | None = None
    derived: tuple[DerivedValueProposal, ...] = ()
    invalid: bool = False

    def propose(self, source):
        if source == "bad":
            return ExtractionProposal(self.rule_id, "fixture", source, " " if self.invalid else self.title, self.derived)
        return None


@pytest.mark.parametrize("template,expected,status", [
    ("{title}{% optional %} ({version}){% endoptional %}", "Song.opus", RenameStatus.READY),
    ("{title} ({version})", None, RenameStatus.ERROR),
])
def test_missing_derived_values_keep_existing_semantics(tmp_path, template, expected, status):
    item = make_plan(tmp_path, {"source.opus": TrackMetadata(title="Song")}, template).items[0]
    assert item.status is status
    assert (item.destination_path.name if item.destination_path else None) == expected
    assert item.context_resolution is not None
    if status is RenameStatus.ERROR:
        assert "version" in item.errors[0]
        assert item.issues[0].code == "filename_generation_failed"


def test_injected_resolver_can_supply_version_without_new_pattern(tmp_path):
    resolver = RuleBasedTemplateContextResolver((FakeRule("fixture", title="Song", derived=(DerivedValueProposal("version", "Cover"),)),))
    item = make_plan(tmp_path, {"source.opus": TrackMetadata(title="bad")}, "{title}{% optional %} ({version}){% endoptional %}", context_resolver=resolver).items[0]
    assert item.destination_path.name == "Song (Cover).opus"
    assert item.context_resolution.traces[0].field_name == "version"


@pytest.mark.parametrize("title", ["Ave Mujica - Ether (Official Music Video)", "君の神様になりたい。 (Cover)", "パメラ covered by 燈"])
def test_no_match_has_same_output_as_default(tmp_path, title):
    raw = TrackMetadata(title=title)
    paths = files(tmp_path, {"source.opus": raw})
    plain = RenamePlanner("{title}", reader=Reader({"source.opus": raw})).plan(paths).items[0]
    extracted = RenamePlanner("{title}", reader=Reader({"source.opus": raw}), context_resolver=concrete()).plan(paths).items[0]
    assert plain.destination_path == extracted.destination_path
    assert plain.status == extracted.status
    assert plain.warnings == extracted.warnings
    assert extracted.effective_metadata is raw
    assert extracted.transformations == ()
    assert extracted.context_resolution.traces == ()


@pytest.mark.parametrize("rules,code", [
    ((FakeRule("a", title="One"), FakeRule("b", title="Two")), "conflicting_extracted_title"),
    ((FakeRule("a", derived=(DerivedValueProposal("version", "Cover"),)), FakeRule("b", derived=(DerivedValueProposal("version", "Live"),))), "conflicting_derived_field"),
    ((FakeRule("a", invalid=True),), "invalid_extraction_proposal"),
])
def test_extraction_errors_are_item_level_and_batch_is_unsafe(tmp_path, rules, code):
    plan = make_plan(tmp_path, {"bad.opus": TrackMetadata(title="bad"), "good.opus": TrackMetadata(title="Good")}, context_resolver=RuleBasedTemplateContextResolver(rules))
    bad, good = plan.items
    assert bad.status is RenameStatus.ERROR
    assert bad.destination_path is None
    assert bad.issues[0].code == code
    assert "Extraction failed" in bad.errors[0]
    assert "a" in bad.errors[0]
    assert bad.context_resolution is None
    assert bad.effective_metadata.title == "bad"
    assert good.status is RenameStatus.READY
    assert good.context_resolution is not None
    assert not plan.is_safe
    assert not preflight(plan).is_valid


def test_sanitization_warning_keeps_semantic_context(tmp_path):
    raw = TrackMetadata(title="Song? ⧸ Artist?")
    item = make_plan(tmp_path, {"source.opus": raw}, "{title} [{title_artist}]", context_resolver=concrete()).items[0]
    assert item.status is RenameStatus.WARNING
    assert item.destination_path.name == "Song_ [Artist_].opus"
    assert item.effective_metadata.title == "Song?"
    assert item.context_resolution.context.derived.title_artist == "Artist?"
    assert item.warnings == ("Filename was adjusted for Windows compatibility",)


def test_duplicate_destinations_after_extraction_keep_context(tmp_path):
    plan = make_plan(tmp_path, {"a.opus": TrackMetadata(title="Artist「Song」"), "b.opus": TrackMetadata(title="Song ⧸ Other")}, context_resolver=concrete())
    assert not plan.is_safe
    for item in plan.items:
        assert item.status is RenameStatus.ERROR
        assert "duplicate_destination" in {issue.code for issue in item.issues}
        assert item.effective_metadata.title == "Song"
        assert item.context_resolution is not None


def test_different_extracted_and_unmatched_titles_do_not_collide(tmp_path):
    plan = make_plan(tmp_path, {"a.opus": TrackMetadata(title="Artist「Song」"), "b.opus": TrackMetadata(title="Song (Live)")}, context_resolver=concrete())
    assert plan.is_safe
    assert [item.destination_path.name for item in plan.items] == ["Song.opus", "Song (Live).opus"]


@pytest.mark.parametrize("names,titles,kind", [
    (("A.opus", "B.opus"), ("Artist「B」", "Artist「C」"), DependencyKind.CHAIN),
    (("A.opus", "B.opus"), ("Artist「B」", "Artist「A」"), DependencyKind.CYCLE),
    (("Song.opus",), ("Artist「song」",), DependencyKind.CASE_ONLY),
])
def test_extraction_preserves_dependency_analysis(tmp_path, names, titles, kind):
    plan = make_plan(tmp_path, dict(zip(names, (TrackMetadata(title=t) for t in titles))), context_resolver=concrete())
    assert plan.is_safe
    assert [group.kind for group in plan.dependencies] == [kind]
    assert all(item.context_resolution is not None for item in plan.items)


def test_unchanged_item_still_has_extraction_provenance(tmp_path):
    item = make_plan(tmp_path, {"Song.opus": TrackMetadata(title="Artist「Song」")}, context_resolver=concrete()).items[0]
    assert item.status is RenameStatus.UNCHANGED
    assert item.context_resolution is not None
    assert len(item.transformations) == 1


def test_unrelated_case_insensitive_destination_is_not_overwritten(tmp_path):
    occupied = tmp_path / "SONG.opus"
    occupied.write_bytes(b"unrelated")
    item = make_plan(tmp_path, {"source.opus": TrackMetadata(title="Artist「Song」")}, context_resolver=concrete()).items[0]
    assert item.status is RenameStatus.ERROR
    assert "unrelated_destination_exists" in {issue.code for issue in item.issues}
    assert item.context_resolution is not None
    assert occupied.read_bytes() == b"unrelated"


def test_early_read_failure_has_no_fake_resolution(tmp_path):
    class FailingReader:
        def read(self, path):
            raise ValueError("failed read")
    paths = files(tmp_path, {"source.opus": None})
    item = RenamePlanner(reader=FailingReader(), context_resolver=concrete()).plan(paths).items[0]
    assert item.status is RenameStatus.ERROR
    assert item.context_resolution is None
    assert item.resolution is None


def test_item_model_keeps_legacy_construction_and_rejects_inconsistent_resolution(tmp_path):
    raw = TrackMetadata(title="Song")
    old = RenamePlanItem(tmp_path / "source.opus", None, raw, RenameStatus.ERROR)
    assert old.context_resolution is None
    final = MetadataResolution(raw, raw)
    context = TemplateContextResolution(final, TemplateContext(raw))
    item = replace(old, context_resolution=context)
    assert item.resolution is final
    assert item.effective_metadata is raw
    with pytest.raises(ValueError):
        replace(item, resolution=MetadataResolution(raw, raw))
    with pytest.raises(ValueError):
        replace(item, metadata=replace(raw))
    with pytest.raises(TypeError):
        replace(old, context_resolution={})


def test_invalid_resolver_result_is_rejected_without_rendering(tmp_path):
    class InvalidResolver:
        def resolve(self, resolution):
            return None
    item = make_plan(tmp_path, {"source.opus": TrackMetadata(title="Song")}, context_resolver=InvalidResolver()).items[0]
    assert item.status is RenameStatus.ERROR
    assert item.destination_path is None
    assert item.issues[0].code == "template_context_resolution_failed"


def test_resolver_cannot_substitute_equal_but_different_raw_metadata(tmp_path):
    class InvalidResolver:
        def resolve(self, resolution):
            raw = replace(resolution.raw_metadata)
            final = MetadataResolution(raw, raw)
            return TemplateContextResolution(final, TemplateContext(raw))
    item = make_plan(tmp_path, {"source.opus": TrackMetadata(title="Song")}, context_resolver=InvalidResolver()).items[0]
    assert item.status is RenameStatus.ERROR
    assert item.issues[0].code == "template_context_resolution_failed"


def test_normalization_failure_has_no_fake_context_resolution(tmp_path):
    class FailingNormalizer:
        def resolve(self, metadata):
            raise ValueError("normalization failed")
    item = make_plan(tmp_path, {"source.opus": TrackMetadata(title="Song")}, normalizer=FailingNormalizer()).items[0]
    assert item.status is RenameStatus.ERROR
    assert item.context_resolution is None
    assert item.resolution is None

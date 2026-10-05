from dataclasses import replace

import pytest
from PySide6.QtCore import Qt

from music_renamer_core import (
    ArtistAliasNormalizer, ArtistAliasRule, DerivedFieldTrace,
    DerivedTemplateFields, JapaneseQuotedTitleRule, MetadataNormalizationPipeline,
    MetadataResolution, MetadataTransformation, RenamePlan, RenamePlanItem,
    RenamePlanner, RenameStatus, RuleBasedTemplateContextResolver,
    TemplateContext, TemplateContextResolution, TitleCleanupNormalizer,
    TitleCleanupRule, TitleCleanupRuleKind, TitleSlashArtistRule, TrackMetadata,
)
from music_renamer_gui.format_editor import FIELD_LABELS, FilenameFormatEditor
from music_renamer_gui.table_model import PreviewTableModel


def project(plan):
    model = PreviewTableModel()
    model.set_plan(plan)
    return model


def tooltip(model, column=3, row=0):
    return model.index(row, column).data(Qt.ItemDataRole.ToolTipRole)


def plan_one(tmp_path, raw, *, normalizer=None):
    class Reader:
        def read(self, path):
            return raw
    path = tmp_path / "source.opus"
    path.write_bytes(b"source")
    return RenamePlanner(
        "【{artist}】 {title}", reader=Reader(), normalizer=normalizer,
        context_resolver=RuleBasedTemplateContextResolver((
            JapaneseQuotedTitleRule("japanese-quote"), TitleSlashArtistRule("slash-artist"),
        )),
    ).plan([path])


def test_togenashi_real_planner_pipeline_is_ordered_and_artist_is_separate(tmp_path):
    raw = TrackMetadata(title="【Official Music Video】トゲナシトゲアリ「偽りの理」", artist="GIRLS BAND CRY Channel")
    normalizer = MetadataNormalizationPipeline((
        ArtistAliasNormalizer((ArtistAliasRule(raw.artist, "TOGENASHI TOGEARI"),)),
        TitleCleanupNormalizer((TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "【Official Music Video】"),)),
    ))
    plan = plan_one(tmp_path, raw, normalizer=normalizer)
    model = project(plan)
    text = tooltip(model)
    assert f"原始標題：{raw.title}" in text
    assert "移除開頭文字：\n【Official Music Video】トゲナシトゲアリ「偽りの理」\n→ トゲナシトゲアリ「偽りの理」" in text
    assert "標題擷取：\nトゲナシトゲアリ「偽りの理」\n→ 偽りの理" in text
    assert text.index("移除開頭文字：") < text.index("標題擷取：") < text.index("最終標題：") < text.index("擷取欄位：")
    assert "最終標題：偽りの理" in text
    assert "Title artist (title_artist)\n值：トゲナシトゲアリ" in text
    assert "類型：Artist「Title」" in text
    assert "來源值：トゲナシトゲアリ「偽りの理」" in text
    assert "規則：japanese-quote" in text
    assert model.index(0, 2).data() == "TOGENASHI TOGEARI"
    assert model.index(0, 3).data() == "偽りの理"
    assert model.index(0, 1).data() == plan.items[0].destination_path.name
    assert model.columnCount() == 6
    artist_text = tooltip(model, 2)
    assert "套用後藝人：TOGENASHI TOGEARI" in artist_text
    assert "title_artist" not in artist_text
    assert "標題擷取" not in artist_text
    assert model.item_at(0) is plan.items[0]


def test_mygo_extraction_only_tooltip_shows_existing_provenance(tmp_path):
    raw = TrackMetadata(title="名無声 ⧸ MyGO!!!!!", artist="MyGO!!!!!")
    model = project(plan_one(tmp_path, raw))
    text = tooltip(model)
    assert text == (
        "原始標題：名無声 ⧸ MyGO!!!!!\n\n"
        "標題擷取：\n名無声 ⧸ MyGO!!!!!\n→ 名無声\n規則：slash-artist\n\n"
        "最終標題：名無声\n\n擷取欄位：\n\nTitle artist (title_artist)\n"
        "值：MyGO!!!!!\n規則：slash-artist\n類型：Title ⧸ Artist\n"
        "來源：title\n來源值：名無声 ⧸ MyGO!!!!!"
    )
    assert model.index(0, 3).data() == "名無声"
    assert tooltip(model, 2) is None
    assert "DerivedFieldTrace(" not in text
    assert "MetadataTransformation(" not in text


def trace_item(tmp_path, *, kind="future-kind", rule_key=None, field="version", value="Cover", extra_trace=False, title_change=True):
    raw = TrackMetadata(title="Original", artist="Canonical")
    final = replace(raw, title="Song") if title_change else raw
    transformations = (MetadataTransformation("title", raw.title, final.title, "title_extraction", rule_key),) if title_change else ()
    resolution = MetadataResolution(raw, final, transformations)
    traces = (DerivedFieldTrace(field, value, "z-first", kind, "title", "actual source snapshot"),)
    if extra_trace:
        traces += (DerivedFieldTrace(field, value, "a-second", kind, "title", "second source snapshot"),)
    context = TemplateContextResolution(resolution, TemplateContext(final, DerivedTemplateFields(**{field: value})), traces)
    return RenamePlanItem(tmp_path / "source.opus", tmp_path / "Song.opus", raw, RenameStatus.READY, context_resolution=context)


@pytest.mark.parametrize("field,value,label", [
    ("version", "Cover", "Version"), ("performer", "燈", "Performer"),
    ("media_type", "MV", "Media type"), ("title_artist", "e\u0301 日本語", "Title artist"),
])
def test_all_derived_labels_share_format_editor_mapping(qtbot, tmp_path, field, value, label):
    item = trace_item(tmp_path, field=field, value=value)
    text = tooltip(project(RenamePlan((item,))))
    editor = FilenameFormatEditor()
    qtbot.addWidget(editor)
    assert FIELD_LABELS[field] == label
    assert editor.field_buttons[field].text() == label
    assert f"{label} ({field})\n值：{value}" in text
    assert "類型：future-kind" in text
    assert "來源值：actual source snapshot" in text
    # Never substitute final/raw title for the provided trace snapshot.
    assert "來源值：Original" not in text
    assert "來源值：Song" not in text


def test_multiple_traces_are_not_sorted_or_deduplicated(tmp_path):
    item = trace_item(tmp_path, extra_trace=True)
    model = project(RenamePlan((item,)))
    text = tooltip(model)
    assert text.count("Version (version)") == 2
    assert text.index("規則：z-first") < text.index("規則：a-second")
    assert "來源值：second source snapshot" in text
    assert item.context_resolution.traces[0].rule_id == "z-first"
    assert tooltip(model) == text


def test_missing_title_rule_key_does_not_invent_provenance(tmp_path):
    raw = TrackMetadata(title="Original")
    final = replace(raw, title="Song")
    resolution = MetadataResolution(raw, final, (MetadataTransformation("title", "Original", "Song", "title_extraction"),))
    item = RenamePlanItem(tmp_path / "source.opus", None, raw, RenameStatus.ERROR, resolution=resolution)
    text = tooltip(project(RenamePlan((item,))))
    assert "標題擷取：" in text
    assert "規則：None" not in text
    assert "規則：" not in text
    assert "擷取欄位：" not in text


def test_derived_only_noop_title_still_has_tooltip(tmp_path):
    item = trace_item(tmp_path, title_change=False)
    text = tooltip(project(RenamePlan((item,))))
    assert "原始標題：Original" in text
    assert "最終標題：Original" in text
    assert "擷取欄位：" in text
    assert "標題擷取：" not in text


@pytest.mark.parametrize("context_present", [False, True])
def test_cleanup_only_format_remains_exactly_compatible(tmp_path, context_present):
    raw = TrackMetadata(title="intro Song end")
    final = replace(raw, title="Song")
    resolution = MetadataResolution(raw, final, (
        MetadataTransformation("title", raw.title, "Song end", "title_remove_prefix", "remove_prefix:intro "),
        MetadataTransformation("title", "Song end", "Song", "title_remove_suffix", "remove_suffix: end"),
    ))
    context = TemplateContextResolution(resolution, TemplateContext(final)) if context_present else None
    item = RenamePlanItem(tmp_path / "source.opus", None, raw, RenameStatus.ERROR, resolution=resolution, context_resolution=context)
    assert tooltip(project(RenamePlan((item,)))) == (
        "原始標題：intro Song end\n套用後標題：Song\n已套用的標題清理：\n"
        "1. 移除開頭文字：intro \n2. 移除結尾文字： end"
    )


@pytest.mark.parametrize("metadata", [None, TrackMetadata(title="Original")])
def test_old_early_error_item_without_context_is_safe(tmp_path, metadata):
    item = RenamePlanItem(tmp_path / "source.opus", None, metadata, RenameStatus.ERROR, errors=("reader failed",))
    model = project(RenamePlan((item,)))
    assert tooltip(model) is None
    assert model.index(0, 4).data() == "錯誤"
    assert model.index(0, 5).data() == "reader failed"


@pytest.mark.parametrize("title", [
    "Ave Mujica - Ether (Official Music Video)", "君の神様になりたい。 (Cover)", "パメラ covered by 燈",
])
def test_no_match_does_not_invent_tooltip_or_trace(tmp_path, title):
    plan = plan_one(tmp_path, TrackMetadata(title=title, artist="Artist"))
    model = project(plan)
    assert tooltip(model) is None
    assert plan.items[0].context_resolution.traces == ()
    assert model.index(0, 3).data() == title


def test_extraction_error_status_and_reason_are_planner_provided(tmp_path):
    plan = plan_one(tmp_path, TrackMetadata(title="Artist「」", artist="Artist"))
    item = plan.items[0]
    model = project(plan)
    assert item.status is RenameStatus.ERROR
    assert item.context_resolution is None
    assert model.index(0, 1).data() == "—"
    assert model.index(0, 4).data() == "錯誤"
    assert item.issues[0].message in model.index(0, 5).data()
    assert "invalid_extraction_proposal" in tooltip(model, 5)
    assert tooltip(model) is None


def test_presentation_does_not_reinvoke_rules_or_mutate_plan(tmp_path, monkeypatch):
    plan = plan_one(tmp_path, TrackMetadata(title="Artist「Song」", artist="Canonical"))
    item = plan.items[0]
    def forbidden(*args, **kwargs):
        pytest.fail("Presentation must not re-extract")
    monkeypatch.setattr(JapaneseQuotedTitleRule, "propose", forbidden)
    monkeypatch.setattr(TitleSlashArtistRule, "propose", forbidden)
    monkeypatch.setattr(RuleBasedTemplateContextResolver, "resolve", forbidden)
    model = project(plan)
    for column in range(6):
        model.index(0, column).data()
        tooltip(model, column)
    assert model.item_at(0) is item
    assert model._plan is plan
    assert item.context_resolution.context.metadata is item.effective_metadata

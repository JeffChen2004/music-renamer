from __future__ import annotations

import base64
import hashlib
import json
import shutil
from pathlib import Path

import pytest
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from PySide6.QtCore import Qt

from music_renamer_core import (
    ArtistAliasRule,
    MutagenMetadataReader,
    RenameStatus,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TrackMetadata,
    TransactionOutcome,
    UndoOutcome,
)
from music_renamer_gui.controller import ApplicationController, PreflightDisposition
from music_renamer_gui.settings import (
    ApplicationSettings,
    ApplicationSettingsStore,
    load_startup_settings,
)
from music_renamer_gui.table_model import PreviewTableModel
from music_renamer_gui.workers import check_plan, execute_plan, execute_undo, plan_folder


CANONICAL_ARTIST = "TOGENASHI TOGEARI"
RAW_ARTIST = "GIRLS BAND CRY Channel"
OFFICIAL_PREFIX = "【Official Music Video】"
ANIME_SUFFIX = " - アニメ「ガールズバンドクライ」"
CLEAN_TITLE = "トゲナシトゲアリ「偽りの理」"
RAW_TITLE = f"{OFFICIAL_PREFIX}{CLEAN_TITLE}{ANIME_SUFFIX}"
PRIMARY_TEMPLATE = "【{artist}】 {title}"
ALIAS_RULES = (ArtistAliasRule(RAW_ARTIST, CANONICAL_ARTIST),)
TITLE_RULES = (
    TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, OFFICIAL_PREFIX),
    TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, ANIME_SUFFIX),
)
SAMPLE_DIRECTORY = Path(__file__).parents[1] / "test_samples"


class MappingReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def prefix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


def _sample(suffix_value: str) -> Path:
    format_id = "774" if suffix_value == ".opus" else "141"
    matches = list(SAMPLE_DIRECTORY.glob(f"*format-{format_id}*{suffix_value}"))
    if len(matches) != 1:
        pytest.skip(f"Ignored real {suffix_value} sample is not available")
    return matches[0]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cover(path: Path) -> bytes:
    if path.suffix.lower() == ".opus":
        return base64.b64decode(OggOpus(path).tags["METADATA_BLOCK_PICTURE"][0])
    return bytes(MP4(path).tags["covr"][0])


def _set_raw_identity_tags(path: Path) -> None:
    if path.suffix.lower() == ".opus":
        audio = OggOpus(path)
        audio.tags["ARTIST"] = [RAW_ARTIST]
        audio.tags["TITLE"] = [RAW_TITLE]
    else:
        audio = MP4(path)
        audio.tags["©ART"] = [RAW_ARTIST]
        audio.tags["©nam"] = [RAW_TITLE]
    audio.save()


def _scan(controller: ApplicationController):
    request = controller.begin_scan()
    assert request is not None
    result = plan_folder(request)
    assert result.failure is None
    assert result.plan is not None
    assert controller.finish_scan(result)
    return result.plan


def _execute(controller: ApplicationController):
    request = controller.begin_preflight()
    assert request is not None
    checked = check_plan(request)
    assert checked.failure is None
    assert controller.finish_preflight(checked) is PreflightDisposition.READY
    execution_request = controller.begin_execution(
        request.task_id,
        allow_warnings=False,
    )
    assert execution_request is not None
    result = execute_plan(execution_request)
    assert result.failure is None
    assert result.execution_result is not None
    assert result.execution_result.outcome is TransactionOutcome.SUCCEEDED
    assert controller.finish_execution(result)
    return result.execution_result


def _undo(controller: ApplicationController):
    request = controller.begin_undo()
    assert request is not None
    result = execute_undo(request, executor=controller.undo_executor)
    assert result.failure is None
    assert result.undo_result is not None
    assert result.undo_result.outcome is UndoOutcome.SUCCEEDED
    assert controller.finish_undo(result)
    return result.undo_result


def _install_reader(
    monkeypatch,
    metadata_by_name: dict[str, TrackMetadata],
) -> None:
    reader = MappingReader(metadata_by_name)
    monkeypatch.setattr(
        "music_renamer_core.planner.MutagenMetadataReader",
        lambda: reader,
    )


@pytest.mark.parametrize("suffix_value", [".opus", ".m4a"])
def test_real_sample_full_cleanup_rename_config_change_undo_and_restart(
    tmp_path: Path,
    suffix_value: str,
) -> None:
    original = _sample(suffix_value)
    original_hash = _sha256(original)
    original_metadata = MutagenMetadataReader().read(original)
    original_cover = _cover(original)
    source = tmp_path / f"downloaded{suffix_value}"
    shutil.copy2(original, source)
    _set_raw_identity_tags(source)
    expected_hash = _sha256(source)
    expected_metadata = MutagenMetadataReader().read(source)
    expected_cover = _cover(source)
    assert expected_metadata.artist == RAW_ARTIST
    assert expected_metadata.title == RAW_TITLE

    settings = ApplicationSettings(ALIAS_RULES, TITLE_RULES)
    settings_path = tmp_path / "settings" / "settings.json"
    ApplicationSettingsStore(settings_path).save(settings)

    startup = load_startup_settings(ApplicationSettingsStore(settings_path))
    assert startup.warning is None
    assert startup.settings == settings
    assert startup.settings.title_cleanup_rules == TITLE_RULES
    controller = ApplicationController(application_settings=startup.settings)
    controller.select_folder(tmp_path)
    controller.set_template_text(PRIMARY_TEMPLATE)

    plan = _scan(controller)
    assert len(plan.items) == 1
    item = plan.items[0]
    destination = tmp_path / f"【{CANONICAL_ARTIST}】 {CLEAN_TITLE}{suffix_value}"
    assert item.status is RenameStatus.READY
    assert item.warnings == ()
    assert item.metadata == expected_metadata
    assert item.metadata.artist == RAW_ARTIST
    assert item.metadata.title == RAW_TITLE
    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == CANONICAL_ARTIST
    assert item.effective_metadata.title == CLEAN_TITLE
    assert item.destination_path == destination
    assert [entry.kind for entry in item.transformations] == [
        "artist_alias",
        "title_remove_prefix",
        "title_remove_suffix",
    ]

    model = PreviewTableModel()
    model.set_plan(plan)
    assert model.index(0, 1).data() == destination.name
    assert model.index(0, 2).data() == CANONICAL_ARTIST
    assert model.index(0, 3).data() == CLEAN_TITLE
    assert model.index(0, 4).data() == "就緒"
    assert model.index(0, 5).data() == ""
    artist_tooltip = model.index(0, 2).data(Qt.ItemDataRole.ToolTipRole)
    assert f"原始藝人：{RAW_ARTIST}" in artist_tooltip
    assert f"套用後藝人：{CANONICAL_ARTIST}" in artist_tooltip
    assert "規則：藝人別名" in artist_tooltip
    title_tooltip = model.index(0, 3).data(Qt.ItemDataRole.ToolTipRole)
    assert f"原始標題：{RAW_TITLE}" in title_tooltip
    assert f"套用後標題：{CLEAN_TITLE}" in title_tooltip
    assert f"1. 移除開頭文字：{OFFICIAL_PREFIX}" in title_tooltip
    assert f"2. 移除結尾文字：{ANIME_SUFFIX}" in title_tooltip

    execution = _execute(controller)
    assert execution.operations[0].source_path == source
    assert execution.operations[0].destination_path == destination
    assert destination.exists()
    assert not source.exists()
    assert _sha256(destination) == expected_hash
    assert MutagenMetadataReader().read(destination) == expected_metadata
    assert _cover(destination) == expected_cover

    renamed_plan = _scan(controller)
    assert renamed_plan.items[0].status is RenameStatus.UNCHANGED
    revision = controller.input_revision
    assert controller.set_template_text("{title}")
    assert controller.input_revision == revision + 1
    assert controller.derive_ui_state().undo_enabled
    assert controller.title_cleanup_rules == TITLE_RULES

    _undo(controller)
    assert source.exists()
    assert not destination.exists()
    assert _sha256(source) == expected_hash
    assert MutagenMetadataReader().read(source) == expected_metadata
    assert MutagenMetadataReader().read(source).artist == RAW_ARTIST
    assert MutagenMetadataReader().read(source).title == RAW_TITLE
    assert _cover(source) == expected_cover
    assert controller.artist_alias_rules == ALIAS_RULES
    assert controller.title_cleanup_rules == TITLE_RULES
    assert ApplicationSettingsStore(settings_path).load() == settings

    controller.set_template_text(PRIMARY_TEMPLATE)
    future = _scan(controller)
    assert future.items[0].destination_path == destination
    assert future.items[0].effective_metadata is not None
    assert future.items[0].effective_metadata.artist == CANONICAL_ARTIST
    assert future.items[0].effective_metadata.title == CLEAN_TITLE
    assert not list(tmp_path.rglob(".music-renamer-*.tmp"))

    assert _sha256(original) == original_hash
    assert MutagenMetadataReader().read(original) == original_metadata
    assert _cover(original) == original_cover


def test_rule_order_edit_removal_and_no_match_replan_from_worker_snapshot(
    tmp_path: Path,
    monkeypatch,
) -> None:
    ordered_source = tmp_path / "ordered.opus"
    real_world_source = tmp_path / "real-world.opus"
    arrow_source = tmp_path / "arrow.opus"
    ordered_source.write_bytes(b"ordered")
    real_world_source.write_bytes(b"real-world")
    arrow_source.write_bytes(b"arrow")
    metadata = {
        ordered_source.name: TrackMetadata(artist="Artist", title="ABSong"),
        real_world_source.name: TrackMetadata(artist=RAW_ARTIST, title=RAW_TITLE),
        arrow_source.name: TrackMetadata(
            artist=CANONICAL_ARTIST,
            title="arrow",
        ),
    }
    _install_reader(monkeypatch, metadata)
    settings_path = tmp_path / "settings.json"
    store = ApplicationSettingsStore(settings_path)
    ordered_rules = (prefix("A"), prefix("B"))
    store.save(ApplicationSettings(ALIAS_RULES, ordered_rules))
    controller = ApplicationController(application_settings=store.load())
    controller.select_folder(tmp_path)
    controller.set_template_text(PRIMARY_TEMPLATE)

    initial = _scan(controller)
    initial_by_source = {item.source_path.name: item for item in initial.items}
    ordered_item = initial_by_source[ordered_source.name]
    assert ordered_item.effective_metadata is not None
    assert ordered_item.effective_metadata.title == "Song"
    assert [entry.rule_key for entry in ordered_item.transformations] == [
        "remove_prefix:A",
        "remove_prefix:B",
    ]
    arrow_item = initial_by_source[arrow_source.name]
    assert arrow_item.effective_metadata is arrow_item.metadata
    assert arrow_item.transformations == ()
    assert arrow_item.destination_path == (
        tmp_path / f"【{CANONICAL_ARTIST}】 arrow.opus"
    )
    assert arrow_item.warnings == ()

    reversed_rules = tuple(reversed(ordered_rules))
    store.update_title_cleanup_rules(reversed_rules)
    revision = controller.input_revision
    assert controller.set_title_cleanup_rules(store.load().title_cleanup_rules)
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert not controller.derive_ui_state().rename_enabled
    request = controller.begin_scan()
    assert request is not None
    assert request.title_cleanup_rules == reversed_rules
    result = plan_folder(request)
    assert result.plan is not None
    assert controller.finish_scan(result)
    reordered_item = next(
        item for item in result.plan.items if item.source_path == ordered_source
    )
    assert reordered_item.effective_metadata is not None
    assert reordered_item.effective_metadata.title == "BSong"
    assert [entry.rule_key for entry in reordered_item.transformations] == [
        "remove_prefix:A"
    ]
    assert store.load().title_cleanup_rules == reversed_rules

    store.update_title_cleanup_rules(TITLE_RULES)
    assert controller.set_title_cleanup_rules(TITLE_RULES)
    cleaned = _scan(controller)
    cleaned_item = next(
        item for item in cleaned.items if item.source_path == real_world_source
    )
    assert cleaned_item.effective_metadata is not None
    assert cleaned_item.effective_metadata.title == CLEAN_TITLE

    edited_rules = (prefix(OFFICIAL_PREFIX), suffix(" - unused"))
    store.update_title_cleanup_rules(edited_rules)
    revision = controller.input_revision
    assert controller.set_title_cleanup_rules(edited_rules)
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert not controller.derive_ui_state().rename_enabled
    edited = _scan(controller)
    edited_item = next(
        item for item in edited.items if item.source_path == real_world_source
    )
    assert edited_item.effective_metadata is not None
    assert edited_item.effective_metadata.title == f"{CLEAN_TITLE}{ANIME_SUFFIX}"

    suffix_only = (suffix(ANIME_SUFFIX),)
    store.update_title_cleanup_rules(suffix_only)
    revision = controller.input_revision
    assert controller.set_title_cleanup_rules(suffix_only)
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert not controller.derive_ui_state().rename_enabled
    removed = _scan(controller)
    removed_item = next(
        item for item in removed.items if item.source_path == real_world_source
    )
    assert removed_item.effective_metadata is not None
    assert removed_item.effective_metadata.title == f"{OFFICIAL_PREFIX}{CLEAN_TITLE}"
    assert [entry.kind for entry in removed_item.transformations] == [
        "artist_alias",
        "title_remove_suffix",
    ]


def test_schema_v1_restart_scans_with_aliases_and_no_title_cleanup(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "legacy.opus"
    source.write_bytes(b"legacy")
    raw = TrackMetadata(artist=RAW_ARTIST, title=RAW_TITLE)
    _install_reader(monkeypatch, {source.name: raw})
    settings_path = tmp_path / "settings.json"
    original = (
        json.dumps(
            {
                "schema_version": 1,
                "artist_aliases": [
                    {"source": RAW_ARTIST, "target": CANONICAL_ARTIST}
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    ).encode()
    settings_path.write_bytes(original)

    startup = load_startup_settings(ApplicationSettingsStore(settings_path))
    assert startup.warning is None
    assert startup.settings.artist_aliases == ALIAS_RULES
    assert startup.settings.title_cleanup_rules == ()
    controller = ApplicationController(application_settings=startup.settings)
    controller.select_folder(tmp_path)
    controller.set_template_text(PRIMARY_TEMPLATE)

    item = _scan(controller).items[0]

    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == CANONICAL_ARTIST
    assert item.effective_metadata.title == RAW_TITLE
    assert [entry.kind for entry in item.transformations] == ["artist_alias"]
    assert item.destination_path == (
        tmp_path / f"【{CANONICAL_ARTIST}】 {RAW_TITLE}.opus"
    )
    assert settings_path.read_bytes() == original

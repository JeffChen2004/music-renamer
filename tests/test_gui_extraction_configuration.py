from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel

from music_renamer_core import (
    ArtistAliasRule,
    ExecutionResult,
    IdentityTemplateContextResolver,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    RuleBasedTemplateContextResolver,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TrackMetadata,
    TransactionOutcome,
)
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.extraction_editor import ExtractionSettingsDialog
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.settings import (
    ApplicationSettings,
    ApplicationSettingsStore,
    ExtractionRuleConfig,
)
from music_renamer_gui.workers import (
    NormalizationConfigSnapshot,
    ScanRequest,
    _context_resolver,
    plan_folder,
)


COMBINATIONS = [(False, False), (True, False), (False, True), (True, True)]


def install_reader(monkeypatch, by_name):
    class Reader:
        def read(self, path):
            return by_name[path.name]
    monkeypatch.setattr("music_renamer_core.planner.MutagenMetadataReader", Reader)


def ready_controller(tmp_path):
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = RenamePlan((RenamePlanItem(
        source_path=tmp_path / "source.opus",
        destination_path=tmp_path / "target.opus",
        metadata=None, status=RenameStatus.READY,
    ),))
    now = datetime.now(timezone.utc)
    execution = ExecutionResult(uuid4(), plan.plan_id, now, now,
                                TransactionOutcome.SUCCEEDED, ())
    controller.record_execution_result(execution)
    controller.accept_plan(plan, revision=controller.input_revision)
    return controller, plan, execution


@pytest.mark.parametrize("quote,slash", COMBINATIONS)
def test_dialog_initial_state_labels_and_independent_toggle_save(qtbot, tmp_path, quote, slash):
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    initial = ExtractionRuleConfig(quote, slash)
    dialog = ExtractionSettingsDialog(initial, store)
    qtbot.addWidget(dialog)
    assert dialog.quote_checkbox.text() == "Artist「Title」"
    assert dialog.slash_checkbox.text() == "Title ⧸ Artist"
    labels = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    assert "トゲナシトゲアリ「偽りの理」 → 偽りの理" in labels
    assert "名無声 ⧸ MyGO!!!!! → 名無声" in labels
    assert "只在格式完全符合" in labels
    assert dialog.quote_checkbox.isChecked() is quote
    assert dialog.slash_checkbox.isChecked() is slash
    dialog.quote_checkbox.toggle()
    assert dialog.slash_checkbox.isChecked() is slash
    dialog.slash_checkbox.toggle()
    qtbot.mouseClick(dialog.button_box.button(QDialogButtonBox.StandardButton.Save), Qt.MouseButton.LeftButton)
    expected = ExtractionRuleConfig(not quote, not slash)
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.saved_config == store.load().extraction_rules == expected
    reopened = ExtractionSettingsDialog(expected, store)
    qtbot.addWidget(reopened)
    assert reopened.quote_checkbox.isChecked() is (not quote)
    assert reopened.slash_checkbox.isChecked() is (not slash)


@pytest.mark.parametrize("mode", ["changed", "same", "cancel", "failure"])
def test_real_dialog_main_window_persistence_first_and_undo_preservation(
    qtbot, monkeypatch, tmp_path, mode,
):
    controller, plan, undo = ready_controller(tmp_path)
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    store.save(ApplicationSettings())
    original = store.path.read_bytes()
    revision = controller.input_revision
    captured = []

    def interact(dialog):
        captured.append(dialog)
        assert controller.active_plan is plan
        assert controller.input_revision == revision
        if mode != "same":
            dialog.quote_checkbox.setChecked(True)
        if mode == "cancel":
            dialog.reject()
        else:
            if mode == "failure":
                def fail(*args):
                    raise PermissionError("denied")
                monkeypatch.setattr("music_renamer_gui.settings.os.replace", fail)
            dialog.save()
            if mode == "failure":
                assert dialog.saved_config is None
                assert dialog.result() != QDialog.DialogCode.Accepted
                assert "settings_write_failed" in dialog.error_label.toolTip()
                dialog.reject()
        # Persistence succeeds before MainWindow updates active state.
        assert controller.extraction_rules == ExtractionRuleConfig()
        return dialog.result()

    monkeypatch.setattr(ExtractionSettingsDialog, "exec", interact)
    window = MainWindow(controller, extraction_settings=store)
    qtbot.addWidget(window)
    assert window.extraction_button.isEnabled()
    qtbot.mouseClick(window.extraction_button, Qt.MouseButton.LeftButton)
    assert len(captured) == 1
    changed = mode == "changed"
    assert controller.extraction_rules == ExtractionRuleConfig(changed, False)
    assert controller.input_revision == revision + int(changed)
    assert controller.active_plan is (None if changed else plan)
    assert window.preview_model.rowCount() == (0 if changed else 1)
    assert window.rename_button.isEnabled() is (not changed)
    assert controller.undoable_execution is undo
    assert controller.latest_execution is undo
    assert window.undo_button.isEnabled()
    if mode in ("cancel", "failure"):
        assert store.path.read_bytes() == original
    assert not list(tmp_path.glob(".music-renamer-settings-*.tmp"))
    assert store.load().extraction_rules == controller.extraction_rules


def test_escape_cancels_without_persistence(qtbot, tmp_path):
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    dialog = ExtractionSettingsDialog(ExtractionRuleConfig(), store)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.quote_checkbox.setChecked(True)
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.saved_config is None
    assert not store.path.exists()


def test_settings_entry_unavailable_or_busy(qtbot, tmp_path):
    controller = ApplicationController()
    window = MainWindow(controller)
    qtbot.addWidget(window)
    assert not window.extraction_button.isEnabled()
    window.extraction_settings = ApplicationSettingsStore(tmp_path / "settings.json")
    for busy in BusyTask:
        controller.set_busy_task(busy)
        window.render_state()
        assert window.extraction_button.isEnabled() is (busy is BusyTask.NONE)


@pytest.mark.parametrize("quote,slash", COMBINATIONS)
def test_fixed_resolver_identity_order_ids_and_frozen_snapshot(tmp_path, quote, slash):
    config = ExtractionRuleConfig(quote, slash)
    controller = ApplicationController(application_settings=ApplicationSettings(extraction_rules=config))
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request.normalization.extraction_rules == config
    with pytest.raises(FrozenInstanceError):
        request.normalization.extraction_rules = ExtractionRuleConfig()
    with pytest.raises(FrozenInstanceError):
        config.artist_quoted_title = not quote
    resolver = _context_resolver(request.normalization.extraction_rules)
    if not quote and not slash:
        assert isinstance(resolver, IdentityTemplateContextResolver)
    else:
        assert isinstance(resolver, RuleBasedTemplateContextResolver)
        assert [rule.rule_id for rule in resolver.rules] == (
            (["builtin.artist_quoted_title"] if quote else [])
            + (["builtin.title_slash_artist"] if slash else [])
        )
        assert [type(rule).__name__ for rule in resolver.rules] == (
            (["JapaneseQuotedTitleRule"] if quote else [])
            + (["TitleSlashArtistRule"] if slash else [])
        )
    controller.set_extraction_rules(ExtractionRuleConfig(not quote, not slash))
    assert request.normalization.extraction_rules == config


@pytest.mark.parametrize("quote,slash", COMBINATIONS)
def test_background_scan_real_world_preview_and_provenance(
    qtbot, monkeypatch, tmp_path, quote, slash,
):
    quote_source = tmp_path / "quote.opus"
    slash_source = tmp_path / "slash.opus"
    quote_source.write_bytes(b"quote source")
    slash_source.write_bytes(b"slash source")
    raw_quote = TrackMetadata(artist="GIRLS BAND CRY Channel",
        title="【Official Music Video】トゲナシトゲアリ「偽りの理」")
    raw_slash = TrackMetadata(artist="MyGO!!!!!", title="名無声 ⧸ MyGO!!!!!")
    install_reader(monkeypatch, {quote_source.name: raw_quote, slash_source.name: raw_slash})
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    settings = ApplicationSettings(
        (ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),),
        (TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "【Official Music Video】"),),
        ExtractionRuleConfig(quote, slash),
    )
    store.save(settings)
    controller = ApplicationController(application_settings=store.load())
    controller.select_folder(tmp_path)
    window = MainWindow(controller, extraction_settings=store)
    qtbot.addWidget(window)
    window.template_edit.setText("【{artist}】 {title}")
    assert controller.template_validation.is_valid
    # A worker must not load disk settings after capturing its request.
    def unexpected_load(*args):
        raise AssertionError("worker read settings")
    monkeypatch.setattr(ApplicationSettingsStore, "load", unexpected_load)
    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: controller.busy_task is BusyTask.NONE, timeout=10000)
    assert controller.active_plan is not None
    assert controller.active_plan.is_safe
    assert window.preview_model.rowCount() == 2
    expected = {
        "quote.opus": ("TOGENASHI TOGEARI", "偽りの理" if quote else "トゲナシトゲアリ「偽りの理」", quote, "artist_quoted_title", raw_quote),
        "slash.opus": ("MyGO!!!!!", "名無声" if slash else "名無声 ⧸ MyGO!!!!!", slash, "title_slash_artist", raw_slash),
    }
    for row, item in enumerate(controller.active_plan.items):
        artist, title, enabled, kind, raw = expected[item.source_path.name]
        assert item.metadata is raw
        assert item.effective_metadata.artist == artist
        assert item.effective_metadata.title == title
        assert window.preview_model.data(window.preview_model.index(row, 1)) == f"【{artist}】 {title}.opus"
        assert window.preview_model.data(window.preview_model.index(row, 2)) == artist
        assert window.preview_model.data(window.preview_model.index(row, 3)) == title
        assert window.preview_model.data(window.preview_model.index(row, 4)) == "就緒"
        tooltip = window.preview_model.data(window.preview_model.index(row, 3), Qt.ItemDataRole.ToolTipRole) or ""
        assert ("標題擷取" in tooltip) is enabled
        if enabled:
            trace, = item.context_resolution.traces
            assert trace.rule_id == "builtin." + kind
            assert trace.extraction_kind == kind
            assert trace.source_value == ("トゲナシトゲアリ「偽りの理」" if kind == "artist_quoted_title" else raw.title)
            assert trace.field_name == "title_artist"
            assert trace.rule_id in tooltip and trace.source_value in tooltip
            assert "最終標題：" + title in tooltip
        else:
            assert item.context_resolution.traces == ()
    assert quote_source.read_bytes() == b"quote source"
    assert slash_source.read_bytes() == b"slash source"
    assert not list(tmp_path.glob("【*.opus"))


def test_stale_result_keeps_old_snapshot_but_cannot_authorize_new_state(monkeypatch, tmp_path):
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw = TrackMetadata(artist="Artist", title="Artist「Song」")
    install_reader(monkeypatch, {source.name: raw})
    controller, _, undo = ready_controller(tmp_path)
    request = controller.begin_scan()
    assert request.normalization.extraction_rules == ExtractionRuleConfig()
    controller.set_extraction_rules(ExtractionRuleConfig(True, False))
    revision = controller.input_revision
    result = plan_folder(request)
    assert result.plan.items[0].effective_metadata.title == raw.title
    assert not controller.finish_scan(result)
    assert controller.active_plan is None
    assert controller.input_revision == revision
    assert controller.undoable_execution is undo
    assert not controller.derive_ui_state().rename_enabled
    new_request = controller.begin_scan()
    assert new_request.normalization.extraction_rules == ExtractionRuleConfig(True, False)
    assert not controller.finish_scan(result)  # old task cannot complete newer scan
    assert controller.finish_scan(plan_folder(new_request))
    assert controller.active_plan.items[0].effective_metadata.title == "Song"


def test_configuration_validation_and_legacy_scan_request(tmp_path):
    request = ScanRequest(1, 0, tmp_path, "{title}", artist_alias_rules=())
    assert request.normalization.extraction_rules == ExtractionRuleConfig()
    with pytest.raises(TypeError):
        ApplicationController(extraction_rules={})
    with pytest.raises(TypeError):
        ApplicationController().set_extraction_rules({})
    with pytest.raises(TypeError):
        NormalizationConfigSnapshot(extraction_rules={})
    with pytest.raises(ValueError):
        ApplicationController(application_settings=ApplicationSettings(), extraction_rules=ExtractionRuleConfig())

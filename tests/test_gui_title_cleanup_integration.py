from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from music_renamer_core import (
    ArtistAliasRule,
    ExecutionResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TransactionOutcome,
)
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.settings import ApplicationSettings, ApplicationSettingsStore
from music_renamer_gui.title_cleanup_editor import TitleCleanupDialog


def prefix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


def ready_plan(directory: Path) -> RenamePlan:
    return RenamePlan(
        (
            RenamePlanItem(
                source_path=directory / "source.opus",
                destination_path=directory / "target.opus",
                metadata=None,
                status=RenameStatus.READY,
            ),
        )
    )


def successful_execution(plan: RenamePlan) -> ExecutionResult:
    now = datetime.now(timezone.utc)
    return ExecutionResult(
        uuid4(),
        plan.plan_id,
        now,
        now,
        TransactionOutcome.SUCCEEDED,
        (),
    )


def test_title_cleanup_button_opens_with_current_rules_and_applies_save(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    initial = (prefix("Initial"),)
    saved = (prefix("Changed"), suffix(" ending"))
    captured = {}

    class AcceptedDialog:
        def __init__(self, rules, settings, parent) -> None:
            captured["rules"] = rules
            captured["settings"] = settings
            self.saved_rules = saved

        def exec(self):
            return QDialog.DialogCode.Accepted

    controller = ApplicationController(title_cleanup_rules=initial)
    controller.select_folder(tmp_path)
    plan = ready_plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    revision = controller.input_revision
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    monkeypatch.setattr(
        "music_renamer_gui.main_window.TitleCleanupDialog",
        AcceptedDialog,
    )
    window = MainWindow(controller, title_cleanup_settings=store)
    qtbot.addWidget(window)

    assert window.title_cleanup_button.isEnabled()
    qtbot.mouseClick(
        window.title_cleanup_button,
        Qt.MouseButton.LeftButton,
    )

    assert captured == {"rules": initial, "settings": store}
    assert controller.title_cleanup_rules == saved
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert window.preview_model.rowCount() == 0
    assert not window.rename_button.isEnabled()


def test_cancelled_title_cleanup_dialog_preserves_preview_and_revision(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    class CancelledDialog:
        saved_rules = None

        def __init__(self, rules, settings, parent) -> None:
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    initial = (prefix("Initial"),)
    controller = ApplicationController(title_cleanup_rules=initial)
    controller.select_folder(tmp_path)
    plan = ready_plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    revision = controller.input_revision
    monkeypatch.setattr(
        "music_renamer_gui.main_window.TitleCleanupDialog",
        CancelledDialog,
    )
    window = MainWindow(
        controller,
        title_cleanup_settings=ApplicationSettingsStore(
            tmp_path / "settings.json"
        ),
    )
    qtbot.addWidget(window)

    qtbot.mouseClick(window.title_cleanup_button, Qt.MouseButton.LeftButton)

    assert controller.title_cleanup_rules == initial
    assert controller.input_revision == revision
    assert controller.active_plan is plan
    assert window.preview_model.rowCount() == 1
    assert window.rename_button.isEnabled()


def test_identical_title_cleanup_save_preserves_current_preview(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    rules = (prefix("Initial"),)

    class AcceptedDialog:
        def __init__(self, existing, settings, parent) -> None:
            self.saved_rules = rules

        def exec(self):
            return QDialog.DialogCode.Accepted

    controller = ApplicationController(title_cleanup_rules=rules)
    controller.select_folder(tmp_path)
    plan = ready_plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    revision = controller.input_revision
    monkeypatch.setattr(
        "music_renamer_gui.main_window.TitleCleanupDialog",
        AcceptedDialog,
    )
    window = MainWindow(
        controller,
        title_cleanup_settings=ApplicationSettingsStore(
            tmp_path / "settings.json"
        ),
    )
    qtbot.addWidget(window)

    qtbot.mouseClick(window.title_cleanup_button, Qt.MouseButton.LeftButton)

    assert controller.input_revision == revision
    assert controller.active_plan is plan
    assert window.preview_model.rowCount() == 1
    assert window.rename_button.isEnabled()


def test_title_cleanup_save_preserves_aliases_in_real_application_store(
    qtbot, tmp_path: Path
) -> None:
    aliases = (ArtistAliasRule("Raw", "Canonical"),)
    old_rules = (prefix("Old"),)
    new_rules = (prefix("New"), suffix(" ending"))
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    store.save(ApplicationSettings(aliases, old_rules))
    dialog = TitleCleanupDialog(new_rules, store)
    qtbot.addWidget(dialog)

    dialog.save()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert store.load() == ApplicationSettings(aliases, new_rules)


def test_reordered_draft_is_persisted_and_reloaded_in_execution_order(
    qtbot, tmp_path: Path
) -> None:
    rules = (prefix("A"), prefix("B"), suffix("C"))
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    store.save(ApplicationSettings(title_cleanup_rules=rules))
    dialog = TitleCleanupDialog(rules, store)
    qtbot.addWidget(dialog)
    dialog.table.selectRow(1)

    assert dialog.move_selected_up()
    dialog.save()

    expected = (prefix("B"), prefix("A"), suffix("C"))
    assert dialog.saved_rules == expected
    assert store.load().title_cleanup_rules == expected


def test_title_cleanup_change_preserves_gui_undo_availability(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    saved = (prefix("Changed"),)

    class AcceptedDialog:
        def __init__(self, rules, settings, parent) -> None:
            self.saved_rules = saved

        def exec(self):
            return QDialog.DialogCode.Accepted

    controller = ApplicationController()
    plan = ready_plan(tmp_path)
    execution = successful_execution(plan)
    controller.record_execution_result(execution)
    undo_executor = controller.undo_executor
    monkeypatch.setattr(
        "music_renamer_gui.main_window.TitleCleanupDialog",
        AcceptedDialog,
    )
    window = MainWindow(
        controller,
        title_cleanup_settings=ApplicationSettingsStore(
            tmp_path / "settings.json"
        ),
    )
    qtbot.addWidget(window)

    qtbot.mouseClick(window.title_cleanup_button, Qt.MouseButton.LeftButton)

    assert controller.latest_execution is execution
    assert controller.undoable_execution is execution
    assert controller.undo_executor is undo_executor
    assert window.undo_button.isEnabled()

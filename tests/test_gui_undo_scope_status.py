"""Undo hints project existing Controller state without executing filesystem work."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt

from music_renamer_core import ExecutionResult, TransactionOutcome, UndoOutcome, UndoResult
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.workers import UndoWorkerResult
from test_gui_shared_library_dialog import window as connection_window


SCOPE = "僅能復原本次啟動、目前資料夾最近一次成功改名；切換資料夾或關閉程式後無法復原。"


@pytest.fixture
def view(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.show()
    return window, controller


def record_success(controller):
    now = datetime.now(timezone.utc)
    execution = ExecutionResult(uuid4(), uuid4(), now, now, TransactionOutcome.SUCCEEDED, ())
    controller.record_execution_result(execution)
    return execution


def assert_scope(window):
    assert window.undo_scope_label.isVisible()
    assert SCOPE in window.undo_scope_label.text()
    assert window.undo_scope_label.textFormat() is Qt.TextFormat.PlainText


def test_no_slot_keeps_scope_visible(view):
    window, controller = view
    assert_scope(window)
    assert "目前沒有可復原操作" in window.undo_scope_label.text()
    assert not controller.derive_ui_state().undo_enabled
    assert not window.undo_button.isEnabled()


def test_available_hint_is_not_a_promise_of_preflight_success(view):
    window, controller = view
    record_success(controller)
    window.render_state()
    assert_scope(window)
    assert "目前可復原" in window.undo_scope_label.text()
    assert "仍須通過檔案狀態檢查" in window.undo_scope_label.text()
    assert window.undo_button.isEnabled() == controller.derive_ui_state().undo_enabled


def test_same_folder_preserves_slot_but_changed_folder_clears_hint(view, tmp_path):
    window, controller = view
    execution = record_success(controller)
    assert not controller.select_folder(tmp_path)
    window.render_state()
    assert controller.undoable_execution is execution
    assert window.undo_button.isEnabled()
    assert controller.select_folder(tmp_path / "other")
    window.render_state()
    assert_scope(window)
    assert controller.undoable_execution is None
    assert not window.undo_button.isEnabled()
    assert "目前沒有可復原操作" in window.undo_scope_label.text()


@pytest.mark.parametrize("task", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_busy_retains_scope_and_disables_undo(view, task):
    window, controller = view
    execution = record_success(controller)
    controller.set_busy_task(task)
    try:
        window.render_state()
        assert_scope(window)
        assert controller.derive_ui_state().busy_message in window.undo_scope_label.text()
        assert "目前暫不可復原" in window.undo_scope_label.text()
        assert not window.undo_button.isEnabled()
        assert controller.undoable_execution is execution
    finally:
        controller.set_busy_task(BusyTask.NONE)
        window.render_state()
    assert window.undo_button.isEnabled()


@pytest.mark.parametrize("outcome,message,available", [
    (UndoOutcome.PREFLIGHT_REJECTED, "發生變更", True),
    (UndoOutcome.FAILED_RESTORED, "可以再次嘗試", True),
    (UndoOutcome.FAILED_RESTORE_INCOMPLETE, "補償不完整", False),
    (UndoOutcome.SUCCEEDED, "成功完成", False),
])
def test_terminal_projection_preserves_original_message(view, outcome, message, available):
    window, controller = view
    execution = record_success(controller)
    request = controller.begin_undo()
    now = datetime.now(timezone.utc)
    result = UndoResult(uuid4(), execution.transaction_id, now, now, outcome, ())
    assert controller.finish_undo(UndoWorkerResult(
        request.task_id, request.revision, execution.transaction_id, undo_result=result))
    before = dict(vars(controller))
    window.render_state()
    assert_scope(window)
    assert message in window.batch_message_label.text()
    assert window.batch_message_label.text() == controller.batch_message
    assert window.undo_button.isEnabled() == available
    assert ("目前可復原" in window.undo_scope_label.text()) == available
    assert vars(controller) == before


def test_render_does_not_submit_work_or_change_controller(view, monkeypatch):
    window, controller = view
    record_success(controller)
    before = dict(vars(controller))

    def forbidden(*args, **kwargs):
        raise AssertionError("Presentation must not submit work")

    for runner, methods in ((window.operation_runner, ("submit_undo", "submit_execution", "submit_preflight")),
                            (window.scan_runner, ("submit",))):
        for method in methods:
            monkeypatch.setattr(runner, method, forbidden)
    window.render_state()
    window.render_state()
    assert vars(controller) == before
    assert_scope(window)


def test_connection_dialog_temporarily_blocks_button_without_losing_slot(connection_window):
    window, runner, _ = connection_window
    execution = record_success(window.controller)
    window.render_state()
    assert window.undo_button.isEnabled()
    state, calls = window.naming_host.session.state, len(runner.calls)
    window.shared_library_button.click()
    dialog = window.shared_library_dialog
    assert dialog is not None and dialog.isVisible()
    assert_scope(window)
    assert window.controller.derive_ui_state().undo_enabled
    assert not window.undo_button.isEnabled()
    assert "共享命名設定視窗開啟中" in window.undo_scope_label.text()
    assert window.controller.undoable_execution is execution
    dialog.reject()
    assert window.undo_button.isEnabled()
    assert "目前可復原" in window.undo_scope_label.text()
    assert window.naming_host.session.state is state and len(runner.calls) == calls

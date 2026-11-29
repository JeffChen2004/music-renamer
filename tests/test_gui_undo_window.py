from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt

from executor_helpers import sample_execution
from music_renamer_core import (
    CompensationState,
    ExecutionResult,
    FinalLocation,
    OperationError,
    RenamePlan,
    UndoOperationResult,
    UndoOutcome,
    UndoResult,
    UndoState,
    ValidationIssue,
)
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.dialogs import undo_failure_details
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.workers import ScanFailure, ScanResult, UndoWorkerResult


class FakeOperationRunner:
    def __init__(self) -> None:
        self.undo_requests = []
        self.undo_callbacks: list[Callable] = []

    def submit_preflight(self, request, on_result) -> None:
        raise AssertionError("Unexpected preflight")

    def submit_execution(self, request, on_result) -> None:
        raise AssertionError("Unexpected execution")

    def submit_undo(self, request, on_result) -> None:
        self.undo_requests.append(request)
        self.undo_callbacks.append(on_result)

    def finish(self, result: UndoResult) -> None:
        request = self.undo_requests[-1]
        self.undo_callbacks[-1](
            UndoWorkerResult(
                request.task_id,
                request.revision,
                request.transaction.transaction_id,
                undo_result=result,
            )
        )


class FakeScanRunner:
    def __init__(self) -> None:
        self.requests = []
        self.callbacks: list[Callable] = []

    def submit(self, request, on_result) -> None:
        self.requests.append(request)
        self.callbacks.append(on_result)

    def finish_empty(self) -> None:
        request = self.requests[-1]
        self.callbacks[-1](
            ScanResult(request.task_id, request.revision, (), RenamePlan(()))
        )


class FakeDialogs:
    def __init__(self) -> None:
        self.undo_failures = []
        self.confirm_calls = 0

    def confirm_rename(self, parent, plan) -> bool:
        self.confirm_calls += 1
        return False

    def show_preflight_failure(self, parent, result) -> None:
        raise AssertionError("Unexpected preflight dialog")

    def show_execution_failure(self, parent, result, worker_failure) -> None:
        raise AssertionError("Unexpected execution dialog")

    def show_operation_in_progress(self, parent, task) -> None:
        pass

    def show_undo_failure(self, parent, result, worker_failure) -> None:
        self.undo_failures.append((result, worker_failure))



def _undo(execution: ExecutionResult, outcome: UndoOutcome) -> UndoResult:
    now = datetime.now(timezone.utc)
    issues = (
        ValidationIssue(
            "undo_destination_identity_changed",
            "Successful destination was modified or replaced",
        ),
    ) if outcome is UndoOutcome.PREFLIGHT_REJECTED else ()
    renamed = execution.operations[0]
    location = (
        FinalLocation.SOURCE if outcome is UndoOutcome.SUCCEEDED else FinalLocation.DESTINATION
    )
    operation = UndoOperationResult(
        item_id=renamed.item_id,
        destination_path=renamed.destination_path,
        temporary_path=None,
        source_path=renamed.source_path,
        undo_state=UndoState.RESTORED if outcome is UndoOutcome.SUCCEEDED else UndoState.NOT_STARTED,
        undo_error=None,
        compensation_state=CompensationState.NOT_NEEDED,
        compensation_errors=(),
        final_location=location,
        final_path=renamed.source_path if location is FinalLocation.SOURCE else renamed.destination_path,
    )
    return UndoResult(uuid4(), execution.transaction_id, now, now, outcome, (operation,), issues)


def _window(qtbot, tmp_path: Path):
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    execution = sample_execution(tmp_path)
    controller.record_execution_result(execution)
    operations = FakeOperationRunner()
    scans = FakeScanRunner()
    dialogs = FakeDialogs()
    window = MainWindow(
        controller,
        scan_runner=scans,
        operation_runner=operations,
        dialog_service=dialogs,
    )
    qtbot.addWidget(window)
    return window, controller, execution, operations, scans, dialogs


def test_undo_click_starts_without_confirmation_and_disables_controls(
    qtbot, tmp_path: Path
) -> None:
    window, controller, execution, operations, _, dialogs = _window(qtbot, tmp_path)

    qtbot.mouseClick(window.undo_button, Qt.MouseButton.LeftButton)

    assert len(operations.undo_requests) == 1
    assert operations.undo_requests[0].transaction is execution
    assert dialogs.confirm_calls == 0
    assert controller.busy_task is BusyTask.UNDOING
    assert not window.browse_button.isEnabled()
    assert not window.template_edit.isEnabled()
    assert not window.scan_button.isEnabled()
    assert not window.rename_button.isEnabled()
    assert not window.undo_button.isEnabled()


def test_successful_undo_clears_button_and_refreshes_preview(qtbot, tmp_path: Path) -> None:
    window, controller, execution, operations, scans, dialogs = _window(qtbot, tmp_path)
    qtbot.mouseClick(window.undo_button, Qt.MouseButton.LeftButton)
    result = _undo(execution, UndoOutcome.SUCCEEDED)

    operations.finish(result)

    assert dialogs.undo_failures == []
    assert controller.undoable_execution is None
    assert controller.busy_task is BusyTask.SCANNING
    assert len(scans.requests) == 1
    assert "復原已成功完成" in window.batch_message_label.text()
    terminal_message = controller.batch_message
    scans.finish_empty()
    assert window.batch_message_label.text() == terminal_message
    assert not window.undo_button.isEnabled()
    qtbot.mouseClick(window.undo_button, Qt.MouseButton.LeftButton)
    assert len(operations.undo_requests) == 1


@pytest.mark.parametrize(
    ("outcome", "slot_preserved", "message"),
    [
        (UndoOutcome.PREFLIGHT_REJECTED, True, "復原未執行，執行前檢查未通過：已重新命名的檔案發生變更"),
        (UndoOutcome.FAILED_RESTORED, True, "已恢復為重新命名後的狀態"),
        (UndoOutcome.FAILED_RESTORE_INCOMPLETE, False, "復原補償不完整"),
    ],
)
def test_undo_failure_dialog_slot_and_refresh_mapping(
    qtbot,
    tmp_path: Path,
    outcome: UndoOutcome,
    slot_preserved: bool,
    message: str,
) -> None:
    window, controller, execution, operations, scans, dialogs = _window(qtbot, tmp_path)
    qtbot.mouseClick(window.undo_button, Qt.MouseButton.LeftButton)
    result = _undo(execution, outcome)

    operations.finish(result)

    assert dialogs.undo_failures == [(result, None)]
    assert (controller.undoable_execution is execution) is slot_preserved
    assert message in window.batch_message_label.text()
    assert controller.busy_task is BusyTask.SCANNING
    assert len(scans.requests) == 1


def test_incomplete_undo_details_include_errors_and_unknown_location(
    tmp_path: Path,
) -> None:
    execution = sample_execution(tmp_path)
    error = OperationError("undo_failed", "Could not restore original", path=tmp_path)
    compensation = OperationError(
        "compensation_failed", "Could not restore renamed state", path=tmp_path
    )
    operation = UndoOperationResult(
        item_id=uuid4(),
        destination_path=tmp_path / "renamed.opus",
        temporary_path=tmp_path / ".music-renamer-undo-test.tmp",
        source_path=tmp_path / "original.opus",
        undo_state=UndoState.FAILED,
        undo_error=error,
        compensation_state=CompensationState.FAILED,
        compensation_errors=(compensation,),
        final_location=FinalLocation.UNKNOWN,
        final_path=None,
    )
    now = datetime.now(timezone.utc)
    result = UndoResult(
        uuid4(),
        execution.transaction_id,
        now,
        now,
        UndoOutcome.FAILED_RESTORE_INCOMPLETE,
        (operation,),
    )

    details = undo_failure_details(result)

    assert f"原始來源：{operation.source_path}" in details
    assert f"重新命名後目標：{operation.destination_path}" in details
    assert "未知 — 請手動檢查" in details
    assert "復原錯誤：Could not restore original" in details
    assert "補償操作錯誤：Could not restore renamed state" in details


@pytest.mark.parametrize(
    ("outcome", "location", "expected"),
    [
        (UndoOutcome.SUCCEEDED, FinalLocation.UNKNOWN, "無法確認"),
        (UndoOutcome.SUCCEEDED, FinalLocation.MISSING, "在已知路徑找不到"),
        (UndoOutcome.FAILED_RESTORED, FinalLocation.UNKNOWN, "已嘗試恢復"),
        (UndoOutcome.FAILED_RESTORE_INCOMPLETE, FinalLocation.UNKNOWN, "復原補償不完整"),
    ],
)
def test_undo_with_unconfirmed_final_location(qtbot, tmp_path, outcome, location, expected):
    window, controller, execution, operations, scans, dialogs = _window(qtbot, tmp_path)
    window.undo_button.click()
    result = _undo(execution, outcome)
    operation = replace(result.operations[0], final_location=location, final_path=None)
    result = replace(result, operations=(operation,))

    operations.finish(result)
    scans.finish_empty()

    assert controller.latest_undo is result
    assert expected in window.batch_message_label.text()
    assert "成功完成" not in window.batch_message_label.text()
    assert "再次嘗試" not in window.batch_message_label.text()
    assert not window.undo_button.isEnabled()
    assert dialogs.undo_failures == [(result, None)]
    assert len(operations.undo_requests) == len(scans.requests) == 1


def test_undo_refresh_failure_preserves_terminal_result(qtbot, tmp_path):
    window, controller, execution, operations, scans, dialogs = _window(qtbot, tmp_path)
    window.undo_button.click()
    result = _undo(execution, UndoOutcome.SUCCEEDED)
    operations.finish(result)
    terminal_message = controller.batch_message
    request = scans.requests[-1]

    scans.callbacks[-1](ScanResult(
        request.task_id, request.revision, failure=ScanFailure("OSError", "access denied")
    ))

    assert controller.latest_undo is result
    assert window.batch_message_label.text().startswith(terminal_message + "\n")
    assert "自動重新整理預覽失敗" in window.batch_message_label.text()
    assert "不是最新檔案狀態" in window.batch_message_label.text()
    assert window.preview_model.rowCount() == 0
    assert not window.rename_button.isEnabled()
    assert not window.undo_button.isEnabled()
    assert len(operations.undo_requests) == len(scans.requests) == 1
    assert not dialogs.undo_failures

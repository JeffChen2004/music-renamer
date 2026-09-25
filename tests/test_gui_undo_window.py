from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt

from music_renamer_core import (
    CompensationState,
    ExecutionResult,
    FinalLocation,
    OperationError,
    RenamePlan,
    TransactionOutcome,
    UndoOperationResult,
    UndoOutcome,
    UndoResult,
    UndoState,
    ValidationIssue,
)
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.dialogs import undo_failure_details
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.workers import ScanResult, UndoWorkerResult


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


def _execution() -> ExecutionResult:
    now = datetime.now(timezone.utc)
    return ExecutionResult(
        uuid4(), uuid4(), now, now, TransactionOutcome.SUCCEEDED, ()
    )


def _undo(execution: ExecutionResult, outcome: UndoOutcome) -> UndoResult:
    now = datetime.now(timezone.utc)
    issues = (
        ValidationIssue(
            "undo_destination_identity_changed",
            "Successful destination was modified or replaced",
        ),
    ) if outcome is UndoOutcome.PREFLIGHT_REJECTED else ()
    return UndoResult(
        uuid4(), execution.transaction_id, now, now, outcome, (), issues
    )


def _window(qtbot, tmp_path: Path):
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    execution = _execution()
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
    assert "Undo completed successfully" in window.batch_message_label.text()
    scans.finish_empty()
    assert not window.undo_button.isEnabled()
    qtbot.mouseClick(window.undo_button, Qt.MouseButton.LeftButton)
    assert len(operations.undo_requests) == 1


@pytest.mark.parametrize(
    ("outcome", "slot_preserved", "message"),
    [
        (UndoOutcome.PREFLIGHT_REJECTED, True, "renamed files have changed"),
        (UndoOutcome.FAILED_RESTORED, True, "renamed state was restored"),
        (UndoOutcome.FAILED_RESTORE_INCOMPLETE, False, "recovery is incomplete"),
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
    execution = _execution()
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

    assert f"Original source: {operation.source_path}" in details
    assert f"Renamed destination: {operation.destination_path}" in details
    assert "Unknown — inspect manually" in details
    assert "Undo error: Could not restore original" in details
    assert "Compensation error: Could not restore renamed state" in details

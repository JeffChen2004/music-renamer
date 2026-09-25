from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent

from music_renamer_core import (
    ExecutionResult,
    FinalLocation,
    ForwardState,
    OperationError,
    PreflightResult,
    RenameOperationResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    RollbackState,
    TransactionOutcome,
    ValidationIssue,
)
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.dialogs import execution_failure_details
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.workers import (
    ExecutionRequest,
    ExecutionWorkerResult,
    PreflightRequest,
    PreflightWorkerResult,
    ScanRequest,
    ScanResult,
)


class FakeOperationRunner:
    def __init__(self) -> None:
        self.preflight_requests: list[PreflightRequest] = []
        self.preflight_callbacks: list[Callable] = []
        self.execution_requests: list[ExecutionRequest] = []
        self.execution_callbacks: list[Callable] = []

    def submit_preflight(self, request, on_result) -> None:
        self.preflight_requests.append(request)
        self.preflight_callbacks.append(on_result)

    def submit_execution(self, request, on_result) -> None:
        self.execution_requests.append(request)
        self.execution_callbacks.append(on_result)

    def finish_preflight(self, issues=()) -> None:
        request = self.preflight_requests[-1]
        self.preflight_callbacks[-1](
            PreflightWorkerResult(
                request.task_id,
                request.revision,
                request.plan.plan_id,
                PreflightResult(
                    request.plan.plan_id,
                    datetime.now(timezone.utc),
                    tuple(issues),
                ),
            )
        )

    def finish_execution(self, result: ExecutionResult) -> None:
        request = self.execution_requests[-1]
        self.execution_callbacks[-1](
            ExecutionWorkerResult(
                request.task_id,
                request.revision,
                request.plan.plan_id,
                execution_result=result,
            )
        )


class FakeScanRunner:
    def __init__(self) -> None:
        self.requests: list[ScanRequest] = []
        self.callbacks: list[Callable] = []

    def submit(self, request, on_result) -> None:
        self.requests.append(request)
        self.callbacks.append(on_result)

    def finish(self, plan: RenamePlan) -> None:
        request = self.requests[-1]
        self.callbacks[-1](
            ScanResult(
                request.task_id,
                request.revision,
                tuple(item.source_path for item in plan.items),
                plan,
            )
        )


class FakeDialogs:
    def __init__(self, *, approve: bool) -> None:
        self.approve = approve
        self.confirmed_plans: list[RenamePlan] = []
        self.preflight_failures = []
        self.execution_failures = []
        self.busy_tasks = []

    def confirm_rename(self, parent, plan) -> bool:
        self.confirmed_plans.append(plan)
        return self.approve

    def show_preflight_failure(self, parent, result) -> None:
        self.preflight_failures.append(result)

    def show_execution_failure(self, parent, result, worker_failure) -> None:
        self.execution_failures.append((result, worker_failure))

    def show_operation_in_progress(self, parent, task) -> None:
        self.busy_tasks.append(task)


def _plan(folder: Path, status: RenameStatus = RenameStatus.READY) -> RenamePlan:
    return RenamePlan(
        (
            RenamePlanItem(
                source_path=folder / "old.opus",
                destination_path=folder / "new.opus",
                metadata=None,
                status=status,
                warnings=("Filename adjusted",) if status is RenameStatus.WARNING else (),
            ),
        )
    )


def _window(qtbot, tmp_path: Path, *, status=RenameStatus.READY, approve=True):
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _plan(tmp_path, status)
    controller.accept_plan(plan, revision=controller.input_revision)
    operations = FakeOperationRunner()
    scans = FakeScanRunner()
    dialogs = FakeDialogs(approve=approve)
    window = MainWindow(
        controller,
        scan_runner=scans,
        operation_runner=operations,
        dialog_service=dialogs,
    )
    qtbot.addWidget(window)
    return window, controller, plan, operations, scans, dialogs


def _execution(plan: RenamePlan, outcome: TransactionOutcome) -> ExecutionResult:
    item = plan.items[0]
    now = datetime.now(timezone.utc)
    error = OperationError("commit_failed", "simulated failure", path=item.destination_path)
    incomplete = outcome is TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE
    operation = RenameOperationResult(
        item_id=item.item_id,
        source_path=item.source_path,
        temporary_path=item.source_path.with_name(".music-renamer-test.tmp"),
        destination_path=item.destination_path,
        forward_state=(
            ForwardState.FAILED
            if outcome in (
                TransactionOutcome.FAILED_ROLLED_BACK,
                TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE,
            )
            else ForwardState.COMMITTED
        ),
        forward_error=(
            error
            if outcome in (
                TransactionOutcome.FAILED_ROLLED_BACK,
                TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE,
            )
            else None
        ),
        rollback_state=(
            RollbackState.FAILED
            if incomplete
            else RollbackState.SUCCEEDED
            if outcome is TransactionOutcome.FAILED_ROLLED_BACK
            else RollbackState.NOT_NEEDED
        ),
        rollback_error=error if incomplete else None,
        final_location=(
            FinalLocation.TEMPORARY
            if incomplete
            else FinalLocation.SOURCE
            if outcome is TransactionOutcome.FAILED_ROLLED_BACK
            else FinalLocation.DESTINATION
        ),
        final_path=(
            item.source_path.with_name(".music-renamer-test.tmp")
            if incomplete
            else item.source_path
            if outcome is TransactionOutcome.FAILED_ROLLED_BACK
            else item.destination_path
        ),
    )
    return ExecutionResult(
        uuid4(), plan.plan_id, now, now, outcome, (operation,)
    )


def test_rename_click_starts_preflight_and_disables_controls(qtbot, tmp_path: Path) -> None:
    window, controller, _, operations, _, _ = _window(qtbot, tmp_path)

    qtbot.mouseClick(window.rename_button, Qt.MouseButton.LeftButton)

    assert len(operations.preflight_requests) == 1
    assert controller.busy_task is BusyTask.PREFLIGHT
    assert not window.browse_button.isEnabled()
    assert not window.template_edit.isEnabled()
    assert not window.scan_button.isEnabled()
    assert not window.rename_button.isEnabled()
    assert not window.undo_button.isEnabled()


def test_confirmation_cancel_has_zero_execution_and_keeps_plan(qtbot, tmp_path: Path) -> None:
    window, controller, plan, operations, _, dialogs = _window(
        qtbot, tmp_path, approve=False
    )
    qtbot.mouseClick(window.rename_button, Qt.MouseButton.LeftButton)

    operations.finish_preflight()

    assert dialogs.confirmed_plans == [plan]
    assert operations.execution_requests == []
    assert controller.active_plan is plan
    assert controller.busy_task is BusyTask.NONE
    assert window.rename_button.isEnabled()
    assert "cancelled" in window.batch_message_label.text().lower()


def test_warning_confirmation_passes_explicit_acknowledgement(qtbot, tmp_path: Path) -> None:
    window, _, plan, operations, _, dialogs = _window(
        qtbot, tmp_path, status=RenameStatus.WARNING, approve=True
    )
    qtbot.mouseClick(window.rename_button, Qt.MouseButton.LeftButton)

    operations.finish_preflight()

    assert dialogs.confirmed_plans == [plan]
    assert len(operations.execution_requests) == 1
    assert operations.execution_requests[0].allow_warnings


def test_plan_changed_inside_confirmation_cannot_start_execution(
    qtbot, tmp_path: Path
) -> None:
    window, controller, _, operations, _, dialogs = _window(qtbot, tmp_path)

    def change_inputs_then_approve(parent, plan) -> bool:
        controller.set_template_text("{title}")
        return True

    dialogs.confirm_rename = change_inputs_then_approve
    qtbot.mouseClick(window.rename_button, Qt.MouseButton.LeftButton)
    operations.finish_preflight()

    assert operations.execution_requests == []
    assert controller.active_plan is None
    assert controller.busy_task is BusyTask.NONE
    assert not window.rename_button.isEnabled()


def test_success_banner_and_fresh_preview_after_execution(qtbot, tmp_path: Path) -> None:
    window, controller, plan, operations, scans, _ = _window(qtbot, tmp_path)
    qtbot.mouseClick(window.rename_button, Qt.MouseButton.LeftButton)
    operations.finish_preflight()

    operations.finish_execution(_execution(plan, TransactionOutcome.SUCCEEDED))

    assert controller.busy_task is BusyTask.SCANNING
    assert len(scans.requests) == 1
    assert "Renamed 1 files successfully" in window.batch_message_label.text()
    fresh = _plan(tmp_path, RenameStatus.UNCHANGED)
    scans.finish(fresh)
    assert controller.active_plan is fresh
    assert window.preview_model.item_at(0).status is RenameStatus.UNCHANGED
    assert "Renamed 1 files successfully" in window.batch_message_label.text()
    assert not window.rename_button.isEnabled()


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (TransactionOutcome.FAILED_ROLLED_BACK, "files were restored"),
        (TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE, "rollback is incomplete"),
    ],
)
def test_failure_result_is_surfaced_and_rescanned(
    qtbot, tmp_path: Path, outcome: TransactionOutcome, message: str
) -> None:
    window, controller, plan, operations, scans, dialogs = _window(qtbot, tmp_path)
    qtbot.mouseClick(window.rename_button, Qt.MouseButton.LeftButton)
    operations.finish_preflight()
    result = _execution(plan, outcome)

    operations.finish_execution(result)

    assert dialogs.execution_failures == [(result, None)]
    assert message in window.batch_message_label.text()
    assert controller.undoable_execution is None
    assert controller.busy_task is BusyTask.SCANNING
    assert len(scans.requests) == 1


def test_invalid_preflight_shows_structured_result_and_rescans(qtbot, tmp_path: Path) -> None:
    window, controller, plan, operations, scans, dialogs = _window(qtbot, tmp_path)
    qtbot.mouseClick(window.rename_button, Qt.MouseButton.LeftButton)
    issue = ValidationIssue("source_replaced", "Source was replaced", plan.items[0].source_path)

    operations.finish_preflight((issue,))

    assert len(dialogs.preflight_failures) == 1
    assert operations.execution_requests == []
    assert controller.busy_task is BusyTask.SCANNING
    assert len(scans.requests) == 1
    assert "Preflight rejected" in window.batch_message_label.text()


def test_incomplete_rollback_details_include_unresolved_location(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    result = _execution(plan, TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE)

    details = execution_failure_details(result)

    assert f"Source: {plan.items[0].source_path}" in details
    assert f"Destination: {plan.items[0].destination_path}" in details
    assert "Final: temporary" in details
    assert ".music-renamer-test.tmp" in details
    assert "simulated failure" in details


def test_rolled_back_failure_details_preserve_core_error(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    result = _execution(plan, TransactionOutcome.FAILED_ROLLED_BACK)

    details = execution_failure_details(result)

    assert "Final: source" in details
    assert "simulated failure" in details


@pytest.mark.parametrize("task", list(BusyTask)[1:])
def test_close_is_blocked_while_operation_is_active(
    qtbot, tmp_path: Path, task: BusyTask
) -> None:
    window, controller, _, _, _, dialogs = _window(qtbot, tmp_path)
    controller.set_busy_task(task)
    event = QCloseEvent()

    window.closeEvent(event)

    assert not event.isAccepted()
    assert dialogs.busy_tasks == [task]

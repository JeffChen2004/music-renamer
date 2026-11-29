from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent
from shiboken6 import delete, isValid

from executor_helpers import successful_execution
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
    UndoOutcome,
    ValidationIssue,
)
from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.dialogs import QtDialogService, execution_failure_details
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.workers import (
    ExecutionRequest,
    ExecutionWorkerResult,
    PreflightRequest,
    PreflightWorkerResult,
    ScanFailure,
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
    if outcome is TransactionOutcome.SUCCEEDED:
        return successful_execution(plan)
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
    assert "已取消重新命名" in window.batch_message_label.text()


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
    assert "已成功重新命名 1 個檔案" in window.batch_message_label.text()
    fresh = _plan(tmp_path, RenameStatus.UNCHANGED)
    scans.finish(fresh)
    assert controller.active_plan is fresh
    assert window.preview_model.item_at(0).status is RenameStatus.UNCHANGED
    assert "已成功重新命名 1 個檔案" in window.batch_message_label.text()
    assert not window.rename_button.isEnabled()


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (TransactionOutcome.FAILED_ROLLED_BACK, "已盡力回復檔案"),
        (TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE, "回復不完整"),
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
    assert "執行前檢查未通過" in window.batch_message_label.text()


def test_incomplete_rollback_details_include_unresolved_location(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    result = _execution(plan, TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE)

    details = execution_failure_details(result)

    assert f"來源：{plan.items[0].source_path}" in details
    assert f"目標：{plan.items[0].destination_path}" in details
    assert "最終位置：暫存位置" in details
    assert ".music-renamer-test.tmp" in details
    assert "simulated failure" in details


def test_rolled_back_failure_details_preserve_core_error(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    result = _execution(plan, TransactionOutcome.FAILED_ROLLED_BACK)

    details = execution_failure_details(result)

    assert "最終位置：來源位置" in details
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


@pytest.mark.parametrize(
    ("location", "message"),
    [
        (FinalLocation.UNKNOWN, "無法確認"),
        (FinalLocation.MISSING, "在已知路徑找不到"),
        (FinalLocation.TEMPORARY, "與預期不符"),
        (FinalLocation.SOURCE, "與預期不符"),
    ],
)
def test_rename_with_unconfirmed_final_location(qtbot, tmp_path, location, message):
    window, controller, plan, operations, scans, dialogs = _window(qtbot, tmp_path)
    window.rename_button.click()
    operations.finish_preflight()
    execution = _execution(plan, TransactionOutcome.SUCCEEDED)
    operation = execution.operations[0]
    final_path = {
        FinalLocation.SOURCE: operation.source_path,
        FinalLocation.TEMPORARY: operation.temporary_path,
    }.get(location)
    operation = replace(
        operation,
        final_location=location,
        final_path=final_path,
        post_execution_identity=None,
    )
    execution = replace(execution, operations=(operation,))

    operations.finish_execution(execution)
    scans.finish(RenamePlan(()))

    assert controller.latest_execution is execution
    assert message in window.batch_message_label.text()
    assert "已成功重新命名" not in window.batch_message_label.text()
    assert not window.undo_button.isEnabled()
    assert dialogs.execution_failures == [(execution, None)]
    assert str(operation.source_path) in execution_failure_details(execution)
    assert len(operations.execution_requests) == len(scans.requests) == 1


@pytest.mark.parametrize("failure", [ScanFailure("OSError", "access denied"), None])
def test_rename_refresh_failure_preserves_terminal_result(qtbot, tmp_path, failure):
    window, controller, plan, operations, scans, _ = _window(qtbot, tmp_path)
    window.rename_button.click()
    operations.finish_preflight()
    execution = _execution(plan, TransactionOutcome.SUCCEEDED)
    operations.finish_execution(execution)
    terminal_message = controller.batch_message
    request = scans.requests[-1]
    finished = ScanResult(request.task_id, request.revision, failure=failure)
    scans.callbacks[-1](finished)

    assert controller.latest_execution is execution
    assert window.batch_message_label.text().startswith(terminal_message + "\n")
    assert "自動重新整理預覽失敗" in window.batch_message_label.text()
    assert "不是最新檔案狀態" in window.batch_message_label.text()
    assert window.preview_model.rowCount() == 0
    assert not window.rename_button.isEnabled()
    assert window.undo_button.isEnabled()
    assert len(operations.execution_requests) == len(scans.requests) == 1

    assert controller.select_folder(tmp_path / "other")
    window.render_state()
    scans.callbacks[-1](finished)
    assert controller.latest_execution is None
    assert not window.undo_button.isEnabled()
    assert window.batch_message_label.text() == "尚無預覽"


@pytest.fixture(params=["rename", "undo"])
def file_operation(qapp, tmp_path, request):
    # These cases control C++ deletion explicitly, including teardown.
    widgets = SimpleNamespace(
        addWidget=lambda window: request.addfinalizer(
            lambda: delete(window) if isValid(window) else None
        )
    )
    if request.param == "rename":
        window, controller, plan, runner, scans, dialogs = _window(widgets, tmp_path)
        window.rename_button.click()
        runner.finish_preflight()
        result = _execution(plan, TransactionOutcome.SUCCEEDED)
        return (
            window, controller, scans, dialogs, runner.execution_requests,
            runner.finish_execution, result, "show_execution_failure",
        )

    from test_gui_undo_window import _undo, _window as undo_window

    window, controller, execution, runner, scans, dialogs = undo_window(widgets, tmp_path)
    window.undo_button.click()
    result = _undo(execution, UndoOutcome.SUCCEEDED)
    return (
        window, controller, scans, dialogs, runner.undo_requests,
        runner.finish, result, "show_undo_failure",
    )


@pytest.mark.parametrize("scenario", ["open", "accepted", "refused", "folder", "generation", "superseded"])
def test_result_dialog_return_respects_close_and_ownership(
    file_operation, qapp, tmp_path, monkeypatch, scenario
):
    window, controller, scans, dialogs, operation_requests, deliver, result, dialog_method = file_operation
    window.show()
    operation = replace(result.operations[0], final_location=FinalLocation.UNKNOWN, final_path=None)
    result = replace(result, operations=(operation,))
    rendered = []
    render_state = window.render_state

    def render():
        rendered.append(isValid(window))
        render_state()

    monkeypatch.setattr(window, "render_state", render)
    if scenario == "refused":
        owner = SimpleNamespace(session=SimpleNamespace(state=SimpleNamespace(reconciliations=("pending reconciliation",))))
        monkeypatch.setattr(window, "naming_close_owners", [owner])
        monkeypatch.setattr(window, "_close_checks", lambda owners: ())
        monkeypatch.setattr(window, "_confirm_unresolved_exit", lambda: False)

    dialog_evidence = {}

    def during_dialog():
        box = qapp.activeModalWidget()
        try:
            dialog_evidence["visible"] = box is not None and box.isVisible()
            if scenario in ("accepted", "refused"):
                dialog_evidence["closed"] = window.close()
            elif scenario == "folder":
                assert controller.select_folder(tmp_path / "other")
            elif scenario == "generation":
                controller.set_naming_readiness(NamingReadiness.PENDING)
                controller.set_naming_readiness(NamingReadiness.WORKING_READY)
            elif scenario == "superseded":
                # A newer scan can settle with the same revision, generation, and displayed result.
                request = controller.begin_scan(preserve_message=True)
                assert request is not None
                assert controller.finish_scan(ScanResult(request.task_id, request.revision, (), RenamePlan(())))
            dialog_evidence["renders"] = len(rendered)
        finally:
            if box is not None:
                box.accept()

    def show(parent, terminal, failure):
        QTimer.singleShot(0, during_dialog)
        getattr(QtDialogService(), dialog_method)(parent, terminal, failure)

    monkeypatch.setattr(dialogs, dialog_method, show)
    deliver(result)
    assert dialog_evidence["visible"]
    if scenario in ("accepted", "refused"):
        assert dialog_evidence["closed"] is (scenario == "accepted")
    if scenario == "accepted":
        assert window._exit_accepted and not window.isVisible()
    if scenario == "refused":
        assert not window._exit_accepted and window.isVisible()

    expected_scans = int(scenario in ("open", "refused"))
    assert (len(scans.requests), len(rendered) - dialog_evidence["renders"], controller.busy_task) == (
        expected_scans, expected_scans, BusyTask.SCANNING if expected_scans else BusyTask.NONE
    )
    if scenario == "folder":
        assert controller.selected_folder == tmp_path / "other"
        assert controller.latest_execution is controller.latest_undo is None
    else:
        assert "無法確認" in controller.batch_message
        assert not controller.derive_ui_state().undo_enabled
    deliver(result)
    assert len(scans.requests) == expected_scans
    assert len(operation_requests) == 1


@pytest.mark.parametrize("lifecycle", ["closed", "closed_then_destroyed", "destroyed_while_scanning"])
def test_late_result_scan_ignores_closed_window(file_operation, monkeypatch, lifecycle):
    window, controller, scans, _, operation_requests, deliver, result, _ = file_operation
    deliver(result)
    assert len(scans.requests) == 1
    assert controller.busy_task is BusyTask.SCANNING
    assert not window.close()  # The close policy still protects an owned active scan.
    request = scans.requests[0]
    if lifecycle != "destroyed_while_scanning":
        scans.callbacks[0](ScanResult(request.task_id, request.revision, (), RenamePlan(())))
        assert controller.busy_task is BusyTask.NONE
        assert window.close() and window._exit_accepted
    else:
        assert not window._exit_accepted
    finished = controller.latest_undo or controller.latest_execution
    assert finished is result
    calls = []
    render_state = window.render_state
    finish_scan = controller.finish_scan

    def record_render():
        calls.append(("render", isValid(window)))
        render_state()

    def record_finish(result):
        calls.append(("finish", isValid(window)))
        return finish_scan(result)

    monkeypatch.setattr(window, "render_state", record_render)
    monkeypatch.setattr(controller, "finish_scan", record_finish)
    if lifecycle != "closed":
        delete(window)
    assert isValid(window) is (lifecycle == "closed")
    before = controller.batch_message
    busy_task = controller.busy_task
    scans.callbacks[0](ScanResult(
        request.task_id, request.revision, failure=ScanFailure("OSError", "late synthetic result")
    ))
    assert calls == []
    assert controller.batch_message == before
    assert controller.busy_task is busy_task
    assert (controller.latest_undo or controller.latest_execution) is finished
    assert len(scans.requests) == len(operation_requests) == 1

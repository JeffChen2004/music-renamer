from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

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
    ValidationIssue,
)
from music_renamer_gui.controller import (
    ApplicationController,
    BusyTask,
    PreflightDisposition,
)
from music_renamer_gui.workers import (
    ExecutionWorkerResult,
    PreflightWorkerResult,
)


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


def _controller_with_plan(folder: Path, status: RenameStatus = RenameStatus.READY):
    controller = ApplicationController()
    controller.select_folder(folder)
    plan = _plan(folder, status)
    assert controller.accept_plan(plan, revision=controller.input_revision)
    return controller, plan


def _preflight_result(request, issues=()) -> PreflightWorkerResult:
    return PreflightWorkerResult(
        request.task_id,
        request.revision,
        request.plan.plan_id,
        PreflightResult(request.plan.plan_id, datetime.now(timezone.utc), tuple(issues)),
    )


def _operation(plan: RenamePlan, *, incomplete: bool = False) -> RenameOperationResult:
    item = plan.items[0]
    error = OperationError("rollback_failed", "Could not restore source", path=item.source_path)
    return RenameOperationResult(
        item_id=item.item_id,
        source_path=item.source_path,
        temporary_path=item.source_path.with_name(".music-renamer-test.tmp"),
        destination_path=item.destination_path,
        forward_state=ForwardState.FAILED if incomplete else ForwardState.COMMITTED,
        forward_error=error if incomplete else None,
        rollback_state=RollbackState.FAILED if incomplete else RollbackState.NOT_NEEDED,
        rollback_error=error if incomplete else None,
        final_location=FinalLocation.TEMPORARY if incomplete else FinalLocation.DESTINATION,
        final_path=(
            item.source_path.with_name(".music-renamer-test.tmp")
            if incomplete
            else item.destination_path
        ),
    )


def _execution(plan: RenamePlan, outcome: TransactionOutcome) -> ExecutionResult:
    if outcome is TransactionOutcome.SUCCEEDED:
        return successful_execution(plan)
    now = datetime.now(timezone.utc)
    item = plan.items[0]
    if outcome is TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE:
        operation = _operation(plan, incomplete=True)
    else:
        operation = replace(
            _operation(plan),
            forward_state={
                TransactionOutcome.NO_OP: ForwardState.NOT_APPLICABLE,
                TransactionOutcome.PREFLIGHT_REJECTED: ForwardState.NOT_STARTED,
                TransactionOutcome.FAILED_ROLLED_BACK: ForwardState.FAILED,
            }[outcome],
            temporary_path=None,
            destination_path=(
                item.source_path if outcome is TransactionOutcome.NO_OP else item.destination_path
            ),
            final_location=FinalLocation.SOURCE,
            final_path=item.source_path,
        )
    return ExecutionResult(
        transaction_id=uuid4(),
        plan_id=plan.plan_id,
        started_at=now,
        finished_at=now,
        outcome=outcome,
        operations=(operation,),
    )


def _reach_confirmation(controller: ApplicationController):
    request = controller.begin_preflight()
    assert request is not None
    assert controller.finish_preflight(_preflight_result(request)) is PreflightDisposition.READY
    return request


def test_rename_unavailable_for_stale_plan(tmp_path: Path) -> None:
    controller, _ = _controller_with_plan(tmp_path)
    controller.input_revision += 1

    assert controller.begin_preflight() is None
    assert controller.busy_task is BusyTask.NONE


def test_preflight_start_and_valid_completion_wait_for_confirmation(tmp_path: Path) -> None:
    controller, plan = _controller_with_plan(tmp_path)

    request = controller.begin_preflight()
    assert request is not None
    assert request.plan is plan
    assert controller.busy_task is BusyTask.PREFLIGHT
    assert not controller.derive_ui_state().rename_enabled
    assert controller.finish_preflight(_preflight_result(request)) is PreflightDisposition.READY
    assert controller.busy_task is BusyTask.PREFLIGHT
    assert controller.active_plan is plan
    assert controller.latest_preflight is not None


def test_invalid_preflight_invalidates_plan_and_requires_refresh(tmp_path: Path) -> None:
    controller, plan = _controller_with_plan(tmp_path)
    request = controller.begin_preflight()
    assert request is not None
    revision = controller.input_revision
    issue = ValidationIssue("source_size_changed", "Source changed", plan.items[0].source_path)

    disposition = controller.finish_preflight(_preflight_result(request, (issue,)))

    assert disposition is PreflightDisposition.REJECTED
    assert controller.active_plan is None
    assert controller.input_revision == revision + 1
    assert controller.busy_task is BusyTask.NONE
    assert "來源檔案大小已變更" in controller.batch_message


def test_stale_preflight_is_discarded_without_confirmation(tmp_path: Path) -> None:
    controller, _ = _controller_with_plan(tmp_path)
    request = controller.begin_preflight()
    assert request is not None
    controller.set_template_text("{title}")

    assert controller.finish_preflight(_preflight_result(request)) is PreflightDisposition.STALE
    assert controller.active_plan is None
    assert controller.latest_preflight is None
    assert controller.batch_message == "尚無預覽"
    assert controller.busy_task is BusyTask.NONE


def test_confirmation_cancel_preserves_plan_and_previous_undo_slot(tmp_path: Path) -> None:
    controller, plan = _controller_with_plan(tmp_path)
    previous = _execution(plan, TransactionOutcome.SUCCEEDED)
    controller.record_execution_result(previous)
    request = _reach_confirmation(controller)

    assert controller.cancel_preflight_confirmation(request.task_id)
    assert controller.active_plan is plan
    assert controller.undoable_execution is previous
    assert controller.busy_task is BusyTask.NONE


def test_warning_requires_explicit_approval(tmp_path: Path) -> None:
    controller, _ = _controller_with_plan(tmp_path, RenameStatus.WARNING)
    request = _reach_confirmation(controller)

    assert controller.begin_execution(request.task_id, allow_warnings=False) is None
    assert controller.busy_task is BusyTask.PREFLIGHT
    execution_request = controller.begin_execution(request.task_id, allow_warnings=True)
    assert execution_request is not None
    assert execution_request.allow_warnings
    assert controller.busy_task is BusyTask.RENAMING


def test_previous_undo_slot_cleared_only_when_execution_really_starts(tmp_path: Path) -> None:
    controller, plan = _controller_with_plan(tmp_path)
    previous = _execution(plan, TransactionOutcome.SUCCEEDED)
    controller.record_execution_result(previous)
    request = _reach_confirmation(controller)
    assert controller.undoable_execution is previous

    execution_request = controller.begin_execution(request.task_id, allow_warnings=False)

    assert execution_request is not None
    assert controller.undoable_execution is None
    assert controller.latest_execution is None


@pytest.mark.parametrize(
    ("outcome", "undoable", "message"),
    [
        (TransactionOutcome.SUCCEEDED, True, "已成功重新命名 1 個檔案。"),
        (TransactionOutcome.NO_OP, False, "沒有檔案需要重新命名。"),
        (TransactionOutcome.PREFLIGHT_REJECTED, False, "重新命名未執行"),
        (TransactionOutcome.FAILED_ROLLED_BACK, False, "已盡力回復檔案"),
        (TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE, False, "回復不完整"),
    ],
)
def test_execution_result_mapping_and_fresh_preview_lifecycle(
    tmp_path: Path,
    outcome: TransactionOutcome,
    undoable: bool,
    message: str,
) -> None:
    controller, plan = _controller_with_plan(tmp_path)
    preflight_request = _reach_confirmation(controller)
    execution_request = controller.begin_execution(
        preflight_request.task_id, allow_warnings=False
    )
    assert execution_request is not None
    revision = controller.input_revision
    execution = _execution(plan, outcome)

    assert controller.finish_execution(
        ExecutionWorkerResult(
            execution_request.task_id,
            execution_request.revision,
            plan.plan_id,
            execution_result=execution,
        )
    )
    assert controller.latest_execution is execution
    assert (controller.undoable_execution is execution) is undoable
    assert message in controller.batch_message
    assert controller.active_plan is None
    assert controller.plan_revision is None
    assert controller.input_revision == revision + 1
    assert controller.busy_task is BusyTask.NONE
    assert controller.begin_scan(preserve_message=True) is not None
    assert controller.busy_task is BusyTask.SCANNING


def test_stale_execution_result_cannot_clear_newer_busy_state(tmp_path: Path) -> None:
    controller, plan = _controller_with_plan(tmp_path)
    preflight_request = _reach_confirmation(controller)
    execution_request = controller.begin_execution(
        preflight_request.task_id, allow_warnings=False
    )
    assert execution_request is not None
    controller.set_busy_task(BusyTask.SCANNING)
    execution = _execution(plan, TransactionOutcome.SUCCEEDED)

    assert not controller.finish_execution(
        ExecutionWorkerResult(
            execution_request.task_id,
            execution_request.revision,
            plan.plan_id,
            execution_result=execution,
        )
    )
    assert controller.busy_task is BusyTask.SCANNING
    assert controller.latest_execution is None


@pytest.mark.parametrize("missing_record", ["identity", "temporary_path", "committed_item"])
def test_rename_result_without_undo_record_keeps_undo_disabled(tmp_path, missing_record):
    controller, plan = _controller_with_plan(tmp_path)
    result = successful_execution(plan)
    operation = result.operations[0]

    if missing_record == "committed_item":
        result = replace(result, operations=())
    else:
        field = "post_execution_identity" if missing_record == "identity" else missing_record
        result = replace(result, operations=(replace(operation, **{field: None}),))

    controller.record_execution_result(result)

    assert controller.latest_execution is result
    assert controller.undoable_execution is None
    assert controller.begin_undo() is None


def test_folder_change_cannot_detach_inflight_rename(tmp_path):
    controller, plan = _controller_with_plan(tmp_path)
    checked = _reach_confirmation(controller)
    request = controller.begin_execution(checked.task_id, allow_warnings=False)
    assert request is not None

    assert not controller.select_folder(tmp_path / "other")
    result = successful_execution(plan)
    completed = ExecutionWorkerResult(request.task_id, request.revision, plan.plan_id, result)
    assert controller.finish_execution(completed)
    assert controller.select_folder(tmp_path / "other")
    assert not controller.finish_execution(completed)
    assert controller.latest_execution is None
    assert controller.begin_undo() is None

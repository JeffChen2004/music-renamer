from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from executor_helpers import sample_execution
from music_renamer_core import (
    ExecutionResult,
    UndoOutcome,
    UndoResult,
)
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.workers import UndoWorkerResult



def _undo(execution: ExecutionResult, outcome: UndoOutcome) -> UndoResult:
    now = datetime.now(timezone.utc)
    return UndoResult(
        undo_id=uuid4(),
        transaction_id=execution.transaction_id,
        started_at=now,
        finished_at=now,
        outcome=outcome,
        operations=(),
    )


def _ready_controller(tmp_path: Path):
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    execution = sample_execution(tmp_path)
    controller.record_execution_result(execution)
    return controller, execution


def test_undo_unavailable_initially_and_programmatic_start_is_safe() -> None:
    controller = ApplicationController()

    assert not controller.derive_ui_state().undo_enabled
    assert controller.begin_undo() is None
    assert controller.busy_task is BusyTask.NONE


def test_successful_rename_enables_undo_and_start_sets_busy(tmp_path: Path) -> None:
    controller, execution = _ready_controller(tmp_path)

    assert controller.derive_ui_state().undo_enabled
    request = controller.begin_undo()

    assert request is not None
    assert request.transaction is execution
    assert controller.busy_task is BusyTask.UNDOING
    state = controller.derive_ui_state()
    assert not state.browse_enabled
    assert not state.template_enabled
    assert not state.scan_enabled
    assert not state.rename_enabled
    assert not state.undo_enabled


def test_successful_undo_clears_slot_and_repeated_undo_is_rejected(
    tmp_path: Path,
) -> None:
    controller, execution = _ready_controller(tmp_path)
    request = controller.begin_undo()
    assert request is not None
    result = _undo(execution, UndoOutcome.SUCCEEDED)

    assert controller.finish_undo(
        UndoWorkerResult(
            request.task_id,
            request.revision,
            execution.transaction_id,
            undo_result=result,
        )
    )
    assert controller.latest_undo is result
    assert controller.undoable_execution is None
    assert "成功完成" in controller.batch_message
    assert not controller.derive_ui_state().undo_enabled
    assert controller.begin_undo() is None


@pytest.mark.parametrize(
    ("outcome", "slot_preserved", "message"),
    [
        (UndoOutcome.PREFLIGHT_REJECTED, True, "復原未執行"),
        (UndoOutcome.FAILED_RESTORED, True, "已恢復為重新命名後的狀態"),
        (UndoOutcome.FAILED_RESTORE_INCOMPLETE, False, "復原補償不完整"),
    ],
)
def test_undo_failure_outcome_mapping_and_refresh(
    tmp_path: Path,
    outcome: UndoOutcome,
    slot_preserved: bool,
    message: str,
) -> None:
    controller, execution = _ready_controller(tmp_path)
    request = controller.begin_undo()
    assert request is not None
    revision = controller.input_revision
    result = _undo(execution, outcome)

    assert controller.finish_undo(
        UndoWorkerResult(
            request.task_id,
            request.revision,
            execution.transaction_id,
            undo_result=result,
        )
    )
    assert controller.latest_undo is result
    assert (controller.undoable_execution is execution) is slot_preserved
    assert message in controller.batch_message
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert controller.busy_task is BusyTask.NONE
    assert controller.begin_scan(preserve_message=True) is not None


def test_template_change_preserves_slot_but_folder_change_clears_it(
    tmp_path: Path,
) -> None:
    controller, execution = _ready_controller(tmp_path)

    controller.set_template_text("{title}")
    assert controller.undoable_execution is execution
    assert controller.derive_ui_state().undo_enabled

    controller.select_folder(tmp_path / "other")
    assert controller.undoable_execution is None
    assert not controller.derive_ui_state().undo_enabled


def test_stale_undo_result_is_ignored(tmp_path: Path) -> None:
    controller, execution = _ready_controller(tmp_path)
    request = controller.begin_undo()
    assert request is not None
    controller.set_busy_task(BusyTask.SCANNING)

    assert not controller.finish_undo(
        UndoWorkerResult(
            request.task_id,
            request.revision,
            execution.transaction_id,
            undo_result=_undo(execution, UndoOutcome.SUCCEEDED),
        )
    )
    assert controller.busy_task is BusyTask.SCANNING
    assert controller.undoable_execution is execution
    assert controller.latest_undo is None


def test_wrong_transaction_result_cannot_clear_active_undo(tmp_path: Path) -> None:
    controller, execution = _ready_controller(tmp_path)
    request = controller.begin_undo()
    assert request is not None

    assert not controller.finish_undo(
        UndoWorkerResult(
            request.task_id,
            request.revision,
            uuid4(),
            undo_result=_undo(execution, UndoOutcome.SUCCEEDED),
        )
    )
    assert controller.busy_task is BusyTask.UNDOING
    assert controller.undoable_execution is execution


def test_folder_change_cannot_detach_inflight_undo(tmp_path):
    controller, execution = _ready_controller(tmp_path)
    request = controller.begin_undo()
    assert request is not None

    assert not controller.select_folder(tmp_path / "other")
    result = _undo(execution, UndoOutcome.SUCCEEDED)
    completed = UndoWorkerResult(request.task_id, request.revision, execution.transaction_id, result)
    assert controller.finish_undo(completed)
    assert controller.select_folder(tmp_path / "other")
    assert not controller.finish_undo(completed)
    assert controller.latest_undo is None
    assert controller.begin_undo() is None

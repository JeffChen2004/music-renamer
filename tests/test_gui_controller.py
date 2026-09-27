from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from music_renamer_core import (
    ExecutionResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TransactionOutcome,
    UndoOutcome,
    UndoResult,
)
from music_renamer_gui.controller import (
    DEFAULT_TEMPLATE,
    ApplicationController,
    BusyTask,
)


def _ready_plan(directory: Path) -> RenamePlan:
    return RenamePlan(
        items=(
            RenamePlanItem(
                source_path=directory / "source.opus",
                destination_path=directory / "target.opus",
                metadata=None,
                status=RenameStatus.READY,
            ),
        )
    )


def _successful_execution(plan: RenamePlan) -> ExecutionResult:
    now = datetime.now(timezone.utc)
    return ExecutionResult(
        transaction_id=uuid4(),
        plan_id=plan.plan_id,
        started_at=now,
        finished_at=now,
        outcome=TransactionOutcome.SUCCEEDED,
        operations=(),
    )


def test_initial_state() -> None:
    controller = ApplicationController()

    state = controller.derive_ui_state()

    assert controller.selected_folder is None
    assert controller.template_text == DEFAULT_TEMPLATE
    assert controller.template_validation.is_valid
    assert controller.template_validation.used_fields == ("artist", "title")
    assert controller.input_revision == 0
    assert controller.active_plan is None
    assert controller.plan_revision is None
    assert controller.undo_executor is not None
    assert state.browse_enabled
    assert state.template_enabled
    assert not state.scan_enabled
    assert not state.rename_enabled
    assert not state.undo_enabled


def test_folder_selection_increments_revision_and_invalidates_plan(
    tmp_path: Path,
) -> None:
    controller = ApplicationController()
    first = tmp_path / "first"
    second = tmp_path / "second"
    controller.select_folder(first)
    plan = _ready_plan(first)
    assert controller.accept_plan(plan, revision=controller.input_revision)

    changed = controller.select_folder(second)

    assert changed
    assert controller.input_revision == 2
    assert controller.active_plan is None
    assert controller.plan_revision is None


def test_selecting_same_folder_does_not_increment_revision(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)

    changed = controller.select_folder(tmp_path)

    assert not changed
    assert controller.input_revision == 1


def test_template_change_increments_revision_and_invalidates_plan(
    tmp_path: Path,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _ready_plan(tmp_path)
    assert controller.accept_plan(plan, revision=controller.input_revision)

    changed = controller.set_template_text("{title}")

    assert changed
    assert controller.input_revision == 2
    assert controller.active_plan is None
    assert controller.plan_revision is None


def test_setting_same_template_does_not_revalidate_or_increment_revision() -> None:
    controller = ApplicationController()
    validation = controller.template_validation

    assert not controller.set_template_text(DEFAULT_TEMPLATE)
    assert controller.input_revision == 0
    assert controller.template_validation is validation


@pytest.mark.parametrize(
    ("template", "issue_code"),
    [
        ("{artist_name}", "unknown_placeholder"),
        ("{artist", "malformed_template"),
        ("   ", "empty_template"),
    ],
)
def test_invalid_template_state_disables_scan_and_rename(
    tmp_path: Path,
    template: str,
    issue_code: str,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.accept_plan(
        _ready_plan(tmp_path),
        revision=controller.input_revision,
    )

    assert controller.set_template_text(template)

    assert not controller.template_validation.is_valid
    assert controller.template_validation.issues[0].code == issue_code
    assert controller.active_plan is None
    assert controller.preview_summary == "No preview"
    assert not controller.derive_ui_state().scan_enabled
    assert not controller.derive_ui_state().rename_enabled


def test_valid_template_and_folder_enable_scan(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.set_template_text("【{artist}】 {title}")

    assert controller.template_validation.is_valid
    assert controller.derive_ui_state().scan_enabled


def test_template_change_preserves_undoable_execution(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _ready_plan(tmp_path)
    execution = _successful_execution(plan)
    controller.record_execution_result(execution)

    controller.set_template_text("{unknown}")

    assert controller.undoable_execution is execution
    assert controller.derive_ui_state().undo_enabled


def test_folder_change_clears_undo_availability(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path / "first")
    plan = _ready_plan(tmp_path / "first")
    execution = _successful_execution(plan)
    controller.record_execution_result(execution)

    controller.select_folder(tmp_path / "second")

    assert controller.undoable_execution is None
    assert not controller.derive_ui_state().undo_enabled


def test_successful_undo_disables_undo(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    execution = _successful_execution(_ready_plan(tmp_path))
    controller.record_execution_result(execution)
    now = datetime.now(timezone.utc)

    controller.record_undo_result(
        UndoResult(
            undo_id=uuid4(),
            transaction_id=execution.transaction_id,
            started_at=now,
            finished_at=now,
            outcome=UndoOutcome.SUCCEEDED,
            operations=(),
        )
    )

    assert controller.undoable_execution is None
    assert not controller.derive_ui_state().undo_enabled


def test_controller_keeps_one_session_undo_executor(tmp_path: Path) -> None:
    controller = ApplicationController()
    undo_executor = controller.undo_executor

    controller.select_folder(tmp_path)
    controller.set_template_text("{title}")

    assert controller.undo_executor is undo_executor


@pytest.mark.parametrize("task", list(BusyTask)[1:])
def test_busy_state_disables_controls(tmp_path: Path, task: BusyTask) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _ready_plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    controller.record_execution_result(_successful_execution(plan))

    controller.set_busy_task(task)
    state = controller.derive_ui_state()

    assert not state.browse_enabled
    assert not state.scan_enabled
    assert not state.rename_enabled
    assert not state.undo_enabled
    assert not state.template_enabled
    assert state.busy_message


def test_stale_plan_revision_prevents_rename(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.active_plan = _ready_plan(tmp_path)
    controller.plan_revision = controller.input_revision - 1

    assert not controller.derive_ui_state().rename_enabled


def test_current_actionable_safe_plan_enables_rename(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _ready_plan(tmp_path)

    assert controller.accept_plan(plan, revision=controller.input_revision)
    assert controller.derive_ui_state().rename_enabled


def test_empty_template_prevents_scan(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.set_template_text("   ")

    assert not controller.derive_ui_state().scan_enabled

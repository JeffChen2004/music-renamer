"""Qt-independent application state and UI policy for the desktop shell."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from music_renamer_core import (
    ExecutionResult,
    ForwardState,
    PreflightResult,
    RenamePlan,
    RenameStatus,
    TemplateValidationResult,
    TransactionOutcome,
    UndoExecutor,
    UndoOutcome,
    UndoResult,
    validate_filename_template,
)

if TYPE_CHECKING:
    from .workers import (
        ExecutionRequest,
        ExecutionWorkerResult,
        PreflightRequest,
        PreflightWorkerResult,
        ScanRequest,
        ScanResult,
        UndoRequest,
        UndoWorkerResult,
    )


DEFAULT_TEMPLATE = "{artist} - {title}"


class BusyTask(str, Enum):
    NONE = "none"
    SCANNING = "scanning"
    PREFLIGHT = "preflight"
    RENAMING = "renaming"
    UNDOING = "undoing"


class PreflightDisposition(str, Enum):
    READY = "ready"
    REJECTED = "rejected"
    FAILED = "failed"
    STALE = "stale"


@dataclass(frozen=True, slots=True)
class DerivedUiState:
    browse_enabled: bool
    scan_enabled: bool
    rename_enabled: bool
    undo_enabled: bool
    template_enabled: bool
    busy_message: str


class ApplicationController:
    """Own session state without duplicating Core naming or safety logic."""

    def __init__(self, *, undo_executor: UndoExecutor | None = None) -> None:
        self.selected_folder: Path | None = None
        self.template_text = DEFAULT_TEMPLATE
        self.template_validation: TemplateValidationResult = (
            validate_filename_template(DEFAULT_TEMPLATE)
        )
        self.input_revision = 0
        self.active_plan: RenamePlan | None = None
        self.plan_revision: int | None = None
        self.busy_task = BusyTask.NONE
        self.latest_execution: ExecutionResult | None = None
        self.latest_preflight: PreflightResult | None = None
        self.undoable_execution: ExecutionResult | None = None
        self.latest_undo: UndoResult | None = None
        self.batch_message = "No preview"
        self.undo_executor = undo_executor or UndoExecutor()
        self._next_task_id = 0
        self._active_scan_id: int | None = None
        self._active_scan_preserve_message = False
        self._active_preflight_id: int | None = None
        self._active_execution_id: int | None = None
        self._active_execution_revision: int | None = None
        self._active_execution_plan_id = None
        self._active_undo_id: int | None = None
        self._active_undo_revision: int | None = None
        self._active_undo_transaction_id = None

    def select_folder(self, folder: str | Path) -> bool:
        selected = Path(os.path.abspath(os.fspath(folder)))
        if selected == self.selected_folder:
            return False
        self.selected_folder = selected
        self.input_revision += 1
        self._invalidate_plan()
        self.latest_execution = None
        self.undoable_execution = None
        self.latest_undo = None
        self.batch_message = "No preview"
        return True

    def set_template_text(self, template: str) -> bool:
        if template == self.template_text:
            return False
        self.template_text = template
        self.template_validation = validate_filename_template(template)
        self.input_revision += 1
        self._invalidate_plan()
        self.batch_message = "No preview"
        return True

    def set_busy_task(self, task: BusyTask) -> None:
        self.busy_task = task

    def begin_scan(self, *, preserve_message: bool = False) -> ScanRequest | None:
        """Capture one immutable scan request; never start a second concurrent scan."""

        if not self.derive_ui_state().scan_enabled:
            return None
        from .workers import ScanRequest

        assert self.selected_folder is not None
        self._next_task_id += 1
        request = ScanRequest(
            task_id=self._next_task_id,
            revision=self.input_revision,
            folder=self.selected_folder,
            template_text=self.template_text,
        )
        self._active_scan_id = request.task_id
        self._active_scan_preserve_message = preserve_message
        self._invalidate_plan()
        self.busy_task = BusyTask.SCANNING
        if not preserve_message:
            self.batch_message = "Scanning…"
        return request

    def finish_scan(self, result: ScanResult) -> bool:
        """Accept only the current task and revision; discard stale results."""

        if (
            self.busy_task is not BusyTask.SCANNING
            or result.task_id != self._active_scan_id
        ):
            return False
        preserve_message = self._active_scan_preserve_message
        previous_message = self.batch_message
        self._active_scan_id = None
        self._active_scan_preserve_message = False
        self.busy_task = BusyTask.NONE
        if result.revision != self.input_revision:
            return False
        if result.failure is not None:
            self._invalidate_plan()
            if not preserve_message:
                self.batch_message = f"Scan failed: {result.failure.message}"
            return True
        if result.plan is None:
            self._invalidate_plan()
            self.batch_message = "Scan failed: no plan was returned."
            return True
        self.accept_plan(result.plan, revision=result.revision)
        if preserve_message:
            self.batch_message = previous_message
        else:
            self.batch_message = (
                "No supported .opus or .m4a files found."
                if not result.candidate_paths
                else "Preview ready."
            )
        return True

    def begin_preflight(self) -> PreflightRequest | None:
        """Capture the current executable plan for read-only GUI preflight."""

        if not self.derive_ui_state().rename_enabled:
            return None
        from .workers import PreflightRequest

        plan = self.active_plan
        assert plan is not None
        self._next_task_id += 1
        request = PreflightRequest(self._next_task_id, self.input_revision, plan)
        self._active_preflight_id = request.task_id
        self.latest_preflight = None
        self.busy_task = BusyTask.PREFLIGHT
        self.batch_message = "Checking filesystem…"
        return request

    def finish_preflight(
        self, result: PreflightWorkerResult
    ) -> PreflightDisposition:
        """Keep a valid preflight owned until confirmation is cancelled or accepted."""

        if (
            self.busy_task is not BusyTask.PREFLIGHT
            or result.task_id != self._active_preflight_id
        ):
            return PreflightDisposition.STALE
        plan = self.active_plan
        if (
            result.revision != self.input_revision
            or self.plan_revision != self.input_revision
            or plan is None
            or result.plan_id != plan.plan_id
        ):
            self._active_preflight_id = None
            self.busy_task = BusyTask.NONE
            return PreflightDisposition.STALE
        if result.failure is not None or result.preflight_result is None:
            message = (
                result.failure.message
                if result.failure is not None
                else "No preflight result was returned."
            )
            self._active_preflight_id = None
            self.busy_task = BusyTask.NONE
            self.latest_preflight = None
            self._invalidate_for_refresh()
            self.batch_message = f"Preflight failed: {message}"
            return PreflightDisposition.FAILED
        self.latest_preflight = result.preflight_result
        if not result.preflight_result.is_valid:
            issue = result.preflight_result.issues[0]
            self._active_preflight_id = None
            self.busy_task = BusyTask.NONE
            self._invalidate_for_refresh()
            self.batch_message = f"Preflight rejected: {issue.message}"
            return PreflightDisposition.REJECTED
        self.batch_message = "Preflight passed. Awaiting confirmation."
        return PreflightDisposition.READY

    def cancel_preflight_confirmation(self, task_id: int) -> bool:
        if (
            self.busy_task is not BusyTask.PREFLIGHT
            or task_id != self._active_preflight_id
        ):
            return False
        self._active_preflight_id = None
        self.busy_task = BusyTask.NONE
        self.batch_message = "Rename cancelled. Preview unchanged."
        return True

    def begin_execution(
        self, preflight_task_id: int, *, allow_warnings: bool
    ) -> ExecutionRequest | None:
        """Start mutation only from the still-current, successfully checked plan."""

        plan = self.active_plan
        if (
            self.busy_task is not BusyTask.PREFLIGHT
            or preflight_task_id != self._active_preflight_id
            or plan is None
            or self.plan_revision != self.input_revision
            or self.latest_preflight is None
            or not self.latest_preflight.is_valid
            or self.latest_preflight.plan_id != plan.plan_id
            or not self._has_current_actionable_plan()
        ):
            return None
        has_warnings = any(item.status is RenameStatus.WARNING for item in plan.items)
        if has_warnings and not allow_warnings:
            return None
        from .workers import ExecutionRequest

        self._next_task_id += 1
        request = ExecutionRequest(
            self._next_task_id,
            self.input_revision,
            plan,
            allow_warnings,
        )
        self._active_preflight_id = None
        self._active_execution_id = request.task_id
        self._active_execution_revision = request.revision
        self._active_execution_plan_id = plan.plan_id
        self.busy_task = BusyTask.RENAMING
        self.latest_execution = None
        self.undoable_execution = None
        self.latest_undo = None
        self.batch_message = "Renaming…"
        return request

    def finish_execution(self, result: ExecutionWorkerResult) -> bool:
        """Map the owned Core result, then invalidate the preview for rescan."""

        if (
            self.busy_task is not BusyTask.RENAMING
            or result.task_id != self._active_execution_id
            or result.revision != self._active_execution_revision
            or result.plan_id != self._active_execution_plan_id
        ):
            return False
        self._active_execution_id = None
        self._active_execution_revision = None
        self._active_execution_plan_id = None
        self.busy_task = BusyTask.NONE
        self.latest_preflight = None

        execution = result.execution_result
        if result.failure is not None or execution is None:
            message = (
                result.failure.message
                if result.failure is not None
                else "No execution result was returned."
            )
            self.latest_execution = None
            self.undoable_execution = None
            self._invalidate_for_refresh()
            self.batch_message = f"Rename failed unexpectedly: {message}"
            return True

        self.latest_execution = execution
        self.undoable_execution = (
            execution
            if execution.outcome is TransactionOutcome.SUCCEEDED
            else None
        )
        committed = sum(
            operation.forward_state is ForwardState.COMMITTED
            for operation in execution.operations
        )
        self.batch_message = {
            TransactionOutcome.SUCCEEDED: f"Renamed {committed} files successfully.",
            TransactionOutcome.PREFLIGHT_REJECTED: (
                "Rename stopped because the filesystem changed before execution."
            ),
            TransactionOutcome.FAILED_ROLLED_BACK: (
                "Rename failed; files were restored by best-effort rollback."
            ),
            TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE: (
                "Rename failed; rollback is incomplete. Review file locations."
            ),
            TransactionOutcome.NO_OP: "No files were renamed.",
        }[execution.outcome]
        self._invalidate_for_refresh()
        return True

    def begin_undo(self) -> UndoRequest | None:
        """Capture the single eligible session transaction for background Undo."""

        if not self.derive_ui_state().undo_enabled:
            return None
        from .workers import UndoRequest

        transaction = self.undoable_execution
        assert transaction is not None
        self._next_task_id += 1
        request = UndoRequest(self._next_task_id, self.input_revision, transaction)
        self._active_undo_id = request.task_id
        self._active_undo_revision = request.revision
        self._active_undo_transaction_id = transaction.transaction_id
        self.busy_task = BusyTask.UNDOING
        self.batch_message = "Undoing…"
        return request

    def finish_undo(self, result: UndoWorkerResult) -> bool:
        """Map an owned Core Undo result and invalidate the preview for rescan."""

        if (
            self.busy_task is not BusyTask.UNDOING
            or result.task_id != self._active_undo_id
            or result.revision != self._active_undo_revision
            or result.transaction_id != self._active_undo_transaction_id
        ):
            return False
        self._active_undo_id = None
        self._active_undo_revision = None
        self._active_undo_transaction_id = None
        self.busy_task = BusyTask.NONE

        undo = result.undo_result
        if result.failure is not None or undo is None:
            message = (
                result.failure.message
                if result.failure is not None
                else "No Undo result was returned."
            )
            self.latest_undo = None
            self.undoable_execution = None
            self.batch_message = (
                f"Undo failed unexpectedly: {message}. Inspect files manually."
            )
            self._invalidate_for_refresh()
            return True

        self.latest_undo = undo
        if undo.outcome is UndoOutcome.SUCCEEDED:
            self.undoable_execution = None
            self.batch_message = "Undo completed successfully."
        elif undo.outcome is UndoOutcome.PREFLIGHT_REJECTED:
            self.batch_message = (
                "Undo cannot continue because one or more renamed files have changed."
            )
        elif undo.outcome is UndoOutcome.FAILED_RESTORED:
            self.batch_message = (
                "Undo failed, but the renamed state was restored. You can retry Undo."
            )
        else:
            self.undoable_execution = None
            self.batch_message = (
                "Undo failed and recovery is incomplete. Inspect files manually."
            )
        self._invalidate_for_refresh()
        return True

    @property
    def preview_summary(self) -> str:
        plan = self.active_plan
        if plan is None or self.plan_revision != self.input_revision:
            return "No preview"
        counts = {status: 0 for status in RenameStatus}
        for item in plan.items:
            counts[item.status] += 1
        return (
            f"{len(plan.items)} files · "
            f"{counts[RenameStatus.READY]} ready · "
            f"{counts[RenameStatus.WARNING]} warnings · "
            f"{counts[RenameStatus.ERROR]} error · "
            f"{counts[RenameStatus.UNCHANGED]} unchanged"
        )

    def accept_plan(self, plan: RenamePlan, *, revision: int) -> bool:
        """Install a plan only when it matches the current inputs."""

        if revision != self.input_revision:
            return False
        self.active_plan = plan
        self.plan_revision = revision
        self.batch_message = "Preview ready"
        return True

    def record_execution_result(self, result: ExecutionResult) -> None:
        """Record an externally produced result without executing anything."""

        self.latest_execution = result
        self.undoable_execution = (
            result if result.outcome is TransactionOutcome.SUCCEEDED else None
        )

    def record_undo_result(self, result: UndoResult) -> None:
        """Record an externally produced Undo result without invoking Undo."""

        self.latest_undo = result
        if result.outcome is UndoOutcome.SUCCEEDED:
            self.undoable_execution = None

    def derive_ui_state(self) -> DerivedUiState:
        idle = self.busy_task is BusyTask.NONE
        return DerivedUiState(
            browse_enabled=idle,
            scan_enabled=(
                idle
                and self.selected_folder is not None
                and self.template_validation.is_valid
            ),
            rename_enabled=idle and self._has_current_actionable_plan(),
            undo_enabled=idle and self._has_undoable_execution(),
            template_enabled=idle,
            busy_message=self._busy_message(),
        )

    def _invalidate_plan(self) -> None:
        self.active_plan = None
        self.plan_revision = None

    def _invalidate_for_refresh(self) -> None:
        self.input_revision += 1
        self._invalidate_plan()

    def _has_current_actionable_plan(self) -> bool:
        plan = self.active_plan
        if plan is None or self.plan_revision != self.input_revision:
            return False
        if not self.template_validation.is_valid:
            return False
        if not plan.is_safe:
            return False
        return any(
            item.status in (RenameStatus.READY, RenameStatus.WARNING)
            for item in plan.items
        )

    def _has_undoable_execution(self) -> bool:
        execution = self.undoable_execution
        if execution is None or execution.outcome is not TransactionOutcome.SUCCEEDED:
            return False
        undo = self.latest_undo
        return not (
            undo is not None
            and undo.transaction_id == execution.transaction_id
            and undo.outcome is UndoOutcome.SUCCEEDED
        )

    def _busy_message(self) -> str:
        return {
            BusyTask.NONE: "",
            BusyTask.SCANNING: "Scanning…",
            BusyTask.PREFLIGHT: "Checking…",
            BusyTask.RENAMING: "Renaming…",
            BusyTask.UNDOING: "Undoing…",
        }[self.busy_task]

"""Small, injectable Qt dialog boundary for rename decisions and results."""

from __future__ import annotations

from typing import Protocol

from PySide6.QtWidgets import QMessageBox, QWidget

from music_renamer_core import (
    ExecutionResult,
    FinalLocation,
    RenamePlan,
    RenameStatus,
    UndoOutcome,
    UndoResult,
)

from .controller import BusyTask
from .workers import PreflightWorkerResult, WorkerFailure


class DialogService(Protocol):
    def confirm_rename(self, parent: QWidget, plan: RenamePlan) -> bool: ...

    def show_preflight_failure(
        self, parent: QWidget, result: PreflightWorkerResult
    ) -> None: ...

    def show_execution_failure(
        self,
        parent: QWidget,
        result: ExecutionResult | None,
        worker_failure: WorkerFailure | None,
    ) -> None: ...

    def show_operation_in_progress(self, parent: QWidget, task: BusyTask) -> None: ...

    def show_undo_failure(
        self,
        parent: QWidget,
        result: UndoResult | None,
        worker_failure: WorkerFailure | None,
    ) -> None: ...


def execution_failure_details(result: ExecutionResult) -> str:
    """Render structured Core diagnostics without losing unresolved locations."""

    details = [
        f"{issue.code}: {issue.message}"
        + (f" ({issue.path})" if issue.path is not None else "")
        for issue in result.preflight_issues
    ]
    for operation in result.operations:
        errors = [
            error.message
            for error in (operation.forward_error, operation.rollback_error)
            if error is not None
        ]
        if operation.final_location is FinalLocation.SOURCE and not errors:
            continue
        line = (
            f"Source: {operation.source_path}\n"
            f"Destination: {operation.destination_path or '—'}\n"
            f"Final: {operation.final_location.value} "
            f"{operation.final_path or '—'}"
        )
        if errors:
            line += "\nError: " + "; ".join(errors)
        details.append(line)
    return "\n\n".join(details)


def undo_failure_details(result: UndoResult) -> str:
    """Render Undo issues and incomplete final locations without guessing."""

    details = [
        f"{issue.code}: {issue.message}"
        + (f" ({issue.path})" if issue.path is not None else "")
        for issue in result.preflight_issues
    ]
    for operation in result.operations:
        errors = []
        if operation.undo_error is not None:
            errors.append(f"Undo error: {operation.undo_error.message}")
        errors.extend(
            f"Compensation error: {error.message}"
            for error in operation.compensation_errors
        )
        if not errors and result.outcome is UndoOutcome.PREFLIGHT_REJECTED:
            continue
        final = (
            "Unknown — inspect manually"
            if operation.final_location is FinalLocation.UNKNOWN
            else f"{operation.final_location.value} {operation.final_path or '—'}"
        )
        line = (
            f"Original source: {operation.source_path}\n"
            f"Renamed destination: {operation.destination_path or '—'}\n"
            f"Final: {final}"
        )
        if errors:
            line += "\n" + "\n".join(errors)
        details.append(line)
    return "\n\n".join(details)


class QtDialogService:
    def confirm_rename(self, parent: QWidget, plan: RenamePlan) -> bool:
        actionable = [
            item
            for item in plan.items
            if item.status in (RenameStatus.READY, RenameStatus.WARNING)
        ]
        warnings = list(
            dict.fromkeys(
                warning
                for item in actionable
                for warning in item.warnings
            )
        )
        warning_count = sum(item.status is RenameStatus.WARNING for item in actionable)
        box = QMessageBox(parent)
        box.setWindowTitle("Confirm rename")
        box.setIcon(
            QMessageBox.Icon.Warning if warning_count else QMessageBox.Icon.Question
        )
        box.setText(f"Rename {len(actionable)} files?")
        information = (
            "Existing unrelated files will not be overwritten. "
            "If an operation fails, best-effort recovery will be attempted."
        )
        if warning_count:
            information = f"{warning_count} items have warnings. {information}"
            if warnings:
                box.setDetailedText("\n".join(warnings))
        box.setInformativeText(information)
        rename_button = box.addButton(
            "Rename anyway" if warning_count else "Rename",
            QMessageBox.ButtonRole.AcceptRole,
        )
        cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel_button)
        box.exec()
        return box.clickedButton() is rename_button

    def show_preflight_failure(
        self, parent: QWidget, result: PreflightWorkerResult
    ) -> None:
        box = QMessageBox(parent)
        box.setWindowTitle("Rename check failed")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("The rename plan is no longer safe to execute.")
        if result.failure is not None:
            box.setInformativeText(result.failure.message)
        elif result.preflight_result is not None:
            box.setInformativeText("Refresh the preview before trying again.")
            box.setDetailedText(
                "\n".join(
                    f"{issue.code}: {issue.message}"
                    + (f" ({issue.path})" if issue.path is not None else "")
                    for issue in result.preflight_result.issues
                )
            )
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()

    def show_execution_failure(
        self,
        parent: QWidget,
        result: ExecutionResult | None,
        worker_failure: WorkerFailure | None,
    ) -> None:
        box = QMessageBox(parent)
        box.setWindowTitle("Rename result")
        box.setIcon(QMessageBox.Icon.Critical)
        if worker_failure is not None:
            box.setText("The rename worker failed unexpectedly.")
            box.setInformativeText(worker_failure.message)
        elif result is not None:
            box.setText(result.outcome.value.replace("_", " ").capitalize())
            details = execution_failure_details(result)
            if details:
                box.setDetailedText(details)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()

    def show_operation_in_progress(self, parent: QWidget, task: BusyTask) -> None:
        QMessageBox.information(
            parent,
            "Operation in progress",
            f"Please wait for the current {task.value} operation to finish.",
        )

    def show_undo_failure(
        self,
        parent: QWidget,
        result: UndoResult | None,
        worker_failure: WorkerFailure | None,
    ) -> None:
        box = QMessageBox(parent)
        box.setWindowTitle("Undo result")
        box.setIcon(QMessageBox.Icon.Critical)
        if worker_failure is not None:
            box.setText("Undo failed unexpectedly. Inspect files manually.")
            box.setInformativeText(worker_failure.message)
        elif result is not None:
            messages = {
                UndoOutcome.PREFLIGHT_REJECTED: (
                    "Undo cannot continue because one or more renamed files have changed."
                ),
                UndoOutcome.FAILED_RESTORED: (
                    "Undo failed, but the renamed state was restored."
                ),
                UndoOutcome.FAILED_RESTORE_INCOMPLETE: (
                    "Undo failed and recovery is incomplete. Inspect files manually."
                ),
                UndoOutcome.SUCCEEDED: "Undo completed successfully.",
            }
            box.setText(messages[result.outcome])
            details = undo_failure_details(result)
            if details:
                box.setDetailedText(details)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()

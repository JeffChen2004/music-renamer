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

from .controller import BusyTask, validation_issue_text, warning_text
from .workers import PreflightWorkerResult, WorkerFailure


_FINAL_LOCATION_TEXT = {
    "source": "來源位置",
    "destination": "目標位置",
    "temporary": "暫存位置",
    "unknown": "未知位置",
}


def _final_location_text(value: str) -> str:
    return _FINAL_LOCATION_TEXT.get(value, value)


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
        f"{issue.code}: {validation_issue_text(issue)}"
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
            f"來源：{operation.source_path}\n"
            f"目標：{operation.destination_path or '—'}\n"
            f"最終位置：{_final_location_text(operation.final_location.value)} "
            f"{operation.final_path or '—'}"
        )
        if errors:
            line += "\n錯誤：" + "; ".join(errors)
        details.append(line)
    return "\n\n".join(details)


def undo_failure_details(result: UndoResult) -> str:
    """Render Undo issues and incomplete final locations without guessing."""

    details = [
        f"{issue.code}: {validation_issue_text(issue)}"
        + (f" ({issue.path})" if issue.path is not None else "")
        for issue in result.preflight_issues
    ]
    for operation in result.operations:
        errors = []
        if operation.undo_error is not None:
            errors.append(f"復原錯誤：{operation.undo_error.message}")
        errors.extend(
            f"補償操作錯誤：{error.message}"
            for error in operation.compensation_errors
        )
        if not errors and result.outcome is UndoOutcome.PREFLIGHT_REJECTED:
            continue
        final = (
            "未知 — 請手動檢查"
            if operation.final_location is FinalLocation.UNKNOWN
            else f"{_final_location_text(operation.final_location.value)} {operation.final_path or '—'}"
        )
        line = (
            f"原始來源：{operation.source_path}\n"
            f"重新命名後目標：{operation.destination_path or '—'}\n"
            f"最終位置：{final}"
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
        box.setWindowTitle("確認重新命名")
        box.setIcon(
            QMessageBox.Icon.Warning if warning_count else QMessageBox.Icon.Question
        )
        box.setText(f"要重新命名 {len(actionable)} 個檔案嗎？")
        information = (
            "不會覆寫既有的不相關檔案。"
            "若操作失敗，程式會盡力回復檔案。"
        )
        if warning_count:
            information = f"有 {warning_count} 個項目含有警告。{information}"
            if warnings:
                box.setDetailedText("\n".join(warning_text(item) for item in warnings))
        box.setInformativeText(information)
        rename_button = box.addButton(
            "仍要重新命名" if warning_count else "重新命名",
            QMessageBox.ButtonRole.AcceptRole,
        )
        cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
        cancel_button.setText("取消")
        box.setDefaultButton(cancel_button)
        box.exec()
        return box.clickedButton() is rename_button

    def show_preflight_failure(
        self, parent: QWidget, result: PreflightWorkerResult
    ) -> None:
        box = QMessageBox(parent)
        box.setWindowTitle("重新命名檢查失敗")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("重新命名計畫已不再適合安全執行。")
        if result.failure is not None:
            box.setInformativeText(result.failure.message)
        elif result.preflight_result is not None:
            box.setInformativeText("請重新整理預覽後再試一次。")
            box.setDetailedText(
                "\n".join(
                    f"{issue.code}: {validation_issue_text(issue)}"
                    + (f" ({issue.path})" if issue.path is not None else "")
                    for issue in result.preflight_result.issues
                )
            )
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.button(QMessageBox.StandardButton.Ok).setText("確定")
        box.exec()

    def show_execution_failure(
        self,
        parent: QWidget,
        result: ExecutionResult | None,
        worker_failure: WorkerFailure | None,
    ) -> None:
        box = QMessageBox(parent)
        box.setWindowTitle("重新命名結果")
        box.setIcon(QMessageBox.Icon.Critical)
        if worker_failure is not None:
            box.setText("重新命名發生未預期錯誤。")
            box.setInformativeText(worker_failure.message)
        elif result is not None:
            messages = {
                "succeeded": "重新命名已成功完成。",
                "preflight_rejected": "執行前檢查未通過。",
                "failed_rolled_back": "重新命名失敗，但已盡力回復檔案。",
                "failed_rollback_incomplete": "重新命名失敗且回復不完整。",
                "no_op": "沒有檔案需要重新命名。",
            }
            box.setText(messages.get(result.outcome.value, result.outcome.value))
            details = execution_failure_details(result)
            if details:
                box.setDetailedText(details)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.button(QMessageBox.StandardButton.Ok).setText("確定")
        box.exec()

    def show_operation_in_progress(self, parent: QWidget, task: BusyTask) -> None:
        box = QMessageBox(parent)
        box.setWindowTitle("操作進行中")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("請等待目前的操作完成。")
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.button(QMessageBox.StandardButton.Ok).setText("確定")
        box.exec()

    def show_undo_failure(
        self,
        parent: QWidget,
        result: UndoResult | None,
        worker_failure: WorkerFailure | None,
    ) -> None:
        box = QMessageBox(parent)
        box.setWindowTitle("復原結果")
        box.setIcon(QMessageBox.Icon.Critical)
        if worker_failure is not None:
            box.setText("復原發生未預期錯誤，請手動檢查檔案。")
            box.setInformativeText(worker_failure.message)
        elif result is not None:
            messages = {
                UndoOutcome.PREFLIGHT_REJECTED: (
                    "一個或多個已重新命名的檔案發生變更，無法繼續復原。"
                ),
                UndoOutcome.FAILED_RESTORED: (
                    "復原失敗，但已恢復為重新命名後的狀態。"
                ),
                UndoOutcome.FAILED_RESTORE_INCOMPLETE: (
                    "復原失敗且復原補償不完整，請手動檢查檔案。"
                ),
                UndoOutcome.SUCCEEDED: "復原已成功完成。",
            }
            box.setText(messages[result.outcome])
            details = undo_failure_details(result)
            if details:
                box.setDetailedText(details)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.button(QMessageBox.StandardButton.Ok).setText("確定")
        box.exec()

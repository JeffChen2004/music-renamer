"""Minimal Qt Widgets shell for Music Renamer."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from music_renamer_core import RenameStatus, TransactionOutcome, UndoOutcome
from shiboken6 import isValid

from .controller import (
    ApplicationController,
    BusyTask,
    NamingReadiness,
    PreflightDisposition,
    rename_location_warning,
    undo_location_warning,
)
from .catalog import CatalogHost, CatalogManagerDialog, default_catalog_path
from .naming_close import commit_naming_close
from .dialogs import DialogService, QtDialogService
from .extraction_editor import ExtractionSettingsDialog
from .format_editor import FilenameFormatEditor
from .preview_table import PreviewTableView
from .settings import ExtractionSettingsWriter
from .table_model import PreviewTableModel
from .workers import (
    ExecutionWorkerResult,
    OperationRunner,
    PreflightWorkerResult,
    ScanFailure,
    ScanResult,
    ScanRunner,
    ThreadPoolOperationRunner,
    ThreadPoolScanRunner,
    UndoWorkerResult,
    WorkerFailure,
)


class MainWindow(QMainWindow):
    def __init__(
        self,
        controller: ApplicationController,
        *,
        scan_runner: ScanRunner | None = None,
        operation_runner: OperationRunner | None = None,
        dialog_service: DialogService | None = None,
        extraction_settings: ExtractionSettingsWriter | None = None,
        manager_runner=None,
    ) -> None:
        super().__init__()
        self.controller = controller
        self.scan_runner = scan_runner or ThreadPoolScanRunner()
        self.operation_runner = operation_runner or ThreadPoolOperationRunner(
            undo_executor=controller.undo_executor
        )
        self.dialog_service = dialog_service or QtDialogService()
        self.extraction_settings = extraction_settings
        self.naming_host = None
        self.manager_host = None
        self.manager_dialog = None
        self._manager_runner = manager_runner
        self._close_in_progress = False
        self._exit_accepted = False
        # Import readers participate in the same nonblocking close policy.
        self.naming_close_owners = []
        self.setWindowTitle("Music Renamer 音樂檔名整理工具")
        self.resize(900, 720)

        self.folder_path_edit = QLineEdit()
        self.folder_path_edit.setReadOnly(True)
        self.folder_path_edit.setPlaceholderText("選擇包含音訊檔案的資料夾")
        self.browse_button = QPushButton("瀏覽…")

        self.format_editor = FilenameFormatEditor()
        self.working_format_status = QLabel()
        self.working_format_status.setObjectName("working_format_status")
        self.working_format_status.setTextFormat(Qt.TextFormat.PlainText)
        self.working_format_status.setWordWrap(True)
        self.working_format_status.setToolTip(
            "工作格式僅供當次使用。若要永久保存，請在「管理命名設定…」編輯範本並保存。")
        self.format_editor.layout().insertWidget(2, self.working_format_status)
        self.template_selector = QComboBox()
        self.template_selector.setObjectName("catalog_template_selector")
        self.template_selector.setPlaceholderText("命名設定尚未就緒")
        self.template_selector.setToolTip("選擇後保存為預設範本；工作格式的臨時編輯不會自動保存。")
        self.manager_button = QPushButton("管理命名設定…")
        self.template_edit = self.format_editor.template_edit
        self.template_validation_label = self.format_editor.validation_label
        self.scan_button = QPushButton("掃描 / 重新整理預覽")
        self.extraction_button = QPushButton("標題擷取…")

        self.preview_model = PreviewTableModel()
        self.preview_table = PreviewTableView()
        self.preview_table.setModel(self.preview_model)
        self.preview_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.preview_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive
        )
        self.preview_table.horizontalHeader().setStretchLastSection(True)

        self.summary_label = QLabel()
        self.naming_status_label = QLabel()
        self.naming_status_label.setWordWrap(True)
        self.batch_message_label = QLabel()
        self.batch_message_label.setTextFormat(Qt.TextFormat.PlainText)
        self.batch_message_label.setWordWrap(True)
        self.rename_button = QPushButton("重新命名")
        self.undo_button = QPushButton("復原")
        self.undo_scope_label = QLabel()
        self.undo_scope_label.setObjectName("undo_scope_label")
        self.undo_scope_label.setTextFormat(Qt.TextFormat.PlainText)
        self.undo_scope_label.setWordWrap(True)

        central = QWidget()
        root_layout = QVBoxLayout(central)

        folder_layout = QHBoxLayout()
        folder_layout.addWidget(QLabel("資料夾："))
        folder_layout.addWidget(self.folder_path_edit, stretch=1)
        folder_layout.addWidget(self.browse_button)
        root_layout.addLayout(folder_layout)

        selector_layout = QHBoxLayout()
        selector_layout.addWidget(QLabel("範本："))
        selector_layout.addWidget(self.template_selector, stretch=1)
        selector_layout.addWidget(self.manager_button)
        root_layout.addLayout(selector_layout)

        template_layout = QHBoxLayout()
        template_layout.addWidget(self.format_editor, stretch=1)
        template_actions = QVBoxLayout()
        template_actions.addWidget(self.scan_button)
        template_actions.addWidget(self.extraction_button)
        template_actions.addStretch(1)
        template_layout.addLayout(template_actions)
        root_layout.addLayout(template_layout)

        root_layout.addWidget(self.preview_table, stretch=1)

        root_layout.addWidget(self.batch_message_label)
        root_layout.addWidget(self.naming_status_label)

        footer_layout = QHBoxLayout()
        footer_layout.addWidget(self.summary_label, stretch=1)
        footer_layout.addWidget(self.undo_button)
        footer_layout.addWidget(self.rename_button)
        root_layout.addLayout(footer_layout)
        root_layout.addWidget(self.undo_scope_label)

        self.setCentralWidget(central)

        self.browse_button.clicked.connect(self._browse_folder)
        self.template_edit.textChanged.connect(self._template_changed)
        self.template_selector.activated.connect(self._template_selection_requested)
        self.manager_button.clicked.connect(self._manager_requested)
        self.scan_button.clicked.connect(self._preview_requested)
        self.extraction_button.clicked.connect(self._extraction_requested)
        self.rename_button.clicked.connect(self._rename_requested)
        self.undo_button.clicked.connect(self._undo_requested)
        self.render_state()

    def render_state(self) -> None:
        ui_state = self.controller.derive_ui_state()
        configuration_locked = self._connection_configuration_locked()
        folder_text = (
            "" if self.controller.selected_folder is None else str(self.controller.selected_folder)
        )
        if self.folder_path_edit.text() != folder_text:
            self.folder_path_edit.setText(folder_text)
        if self.template_edit.text() != self.controller.template_text:
            blocker = QSignalBlocker(self.template_edit)
            self.template_edit.setText(self.controller.template_text)
            del blocker

        self.browse_button.setEnabled(ui_state.browse_enabled and not configuration_locked)
        self.scan_button.setEnabled(ui_state.scan_enabled and not configuration_locked)
        self.rename_button.setEnabled(ui_state.rename_enabled and not configuration_locked)
        self.undo_button.setEnabled(ui_state.undo_enabled and not configuration_locked)
        if self.controller.busy_task is not BusyTask.NONE:
            undo_status = ui_state.busy_message + "目前暫不可復原。"
        elif configuration_locked:
            undo_status = "命名設定處理中；目前暫不可復原。"
        elif ui_state.undo_enabled:
            undo_status = "目前可復原最近一次成功改名；執行前仍須通過檔案狀態檢查。"
        else:
            undo_status = "目前沒有可復原操作。"
        self.undo_scope_label.setText(
            undo_status + "\n僅能復原本次啟動、目前資料夾最近一次成功改名；"
            "切換資料夾或關閉程式後無法復原。"
        )
        self.format_editor.set_editor_enabled(ui_state.template_enabled and not configuration_locked)
        self.extraction_button.setEnabled(
            not configuration_locked and ui_state.alias_editor_enabled and self.extraction_settings is not None
        )
        self.extraction_button.setToolTip(
            "" if self.extraction_settings is not None else "標題擷取設定目前無法使用。"
        )
        self.format_editor.set_validation(self.controller.template_validation)
        self._render_working_format_status()
        self.preview_model.set_plan(self.controller.active_plan)
        self.summary_label.setText(self.controller.preview_summary)
        self.batch_message_label.setText(self.controller.batch_message)
        self.batch_message_label.setToolTip(
            self.controller.settings_warning_details or ""
        )
        self.statusBar().showMessage(ui_state.busy_message)
        self.naming_status_label.setText(
            self.naming_host.status_text if self.naming_host is not None else
            "命名設定未就緒：" + self.controller.naming_error
            if self.controller.naming_error else "命名設定尚未就緒。"
        )
        self._render_template_selector()
        self.manager_button.setEnabled(self._manager_available())

    def _manager_finished(self, result):
        dialog = self.manager_dialog
        self.manager_dialog = None
        if dialog is not None and isValid(dialog):
            dialog.deleteLater()
        self.render_state()

    def _confirm_discard_working_text(self):
        return QMessageBox.question(self, "切換範本", "放棄當次工作格式，保存並使用所選範本？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _browse_folder(self) -> None:
        if self._connection_configuration_locked():
            return
        initial = (
            ""
            if self.controller.selected_folder is None
            else str(self.controller.selected_folder)
        )
        selected = QFileDialog.getExistingDirectory(
            self,
            "選擇音樂資料夾",
            initial,
        )
        if not selected:
            return
        self.controller.select_folder(Path(selected))
        self.render_state()

    def _template_changed(self, text: str) -> None:
        if self._connection_configuration_locked():
            return
        self.controller.set_template_text(text)
        self.render_state()

    def _preview_requested(self) -> None:
        self._start_scan()

    def _extraction_requested(self) -> None:
        if self._connection_configuration_locked():
            return
        if self.extraction_settings is None:
            return
        dialog = ExtractionSettingsDialog(
            self.controller.extraction_rules, self.extraction_settings, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.saved_config is None:
            return
        had_warning = self.controller.settings_warning_details is not None
        changed = self.controller.set_extraction_rules(dialog.saved_config)
        self.controller.clear_settings_warning()
        if not changed and had_warning:
            self.controller.batch_message = "標題擷取設定已儲存。"
        self.render_state()

    def _window_is_open(self) -> bool:
        return isValid(self) and not self._exit_accepted

    def _start_scan(self, *, preserve_message: bool = False) -> None:
        if (
            not self._window_is_open()
            or self._close_in_progress
            or self._connection_configuration_locked()
        ):
            return
        request = self.controller.begin_scan(preserve_message=preserve_message)
        if request is None:
            return
        self.render_state()
        try:
            self.scan_runner.submit(request, self._scan_completed)
        except Exception as exc:
            self._scan_completed(
                ScanResult(
                    request.task_id,
                    request.revision,
                    failure=ScanFailure(type(exc).__name__, str(exc) or type(exc).__name__),
                )
            )

    def _scan_completed(self, result: ScanResult) -> None:
        if not self._window_is_open():
            return
        previous_task = self.controller.busy_task
        accepted = self.controller.finish_scan(result)
        # An owned but stale result can still release the scan's busy state.
        if not self._close_in_progress and (accepted or self.controller.busy_task is not previous_task):
            self.render_state()

    def _refresh_after_operation(self, task_id: int, revision: int, naming_generation: int) -> None:
        if (
            self._window_is_open()
            and self.controller.is_latest_task(task_id)
            and self.controller.input_revision == revision
            and self.controller.naming_generation == naming_generation
        ):
            self._start_scan(preserve_message=True)

    def _rename_requested(self) -> None:
        if self._connection_configuration_locked():
            return
        request = self.controller.begin_preflight()
        if request is None:
            self.render_state()
            return
        self.render_state()
        try:
            self.operation_runner.submit_preflight(request, self._preflight_completed)
        except Exception as exc:
            self._preflight_completed(
                PreflightWorkerResult(
                    request.task_id,
                    request.revision,
                    request.plan.plan_id,
                    failure=WorkerFailure(type(exc).__name__, str(exc) or type(exc).__name__),
                )
            )

    def _preflight_completed(self, result: PreflightWorkerResult) -> None:
        disposition = self.controller.finish_preflight(result)
        self.render_state()
        if disposition is PreflightDisposition.STALE:
            return
        if disposition is not PreflightDisposition.READY:
            self.dialog_service.show_preflight_failure(self, result)
            self._start_scan(preserve_message=True)
            return

        plan = self.controller.active_plan
        if plan is None or not self.dialog_service.confirm_rename(self, plan):
            self.controller.cancel_preflight_confirmation(result.task_id)
            self.render_state()
            return
        allow_warnings = any(item.status is RenameStatus.WARNING for item in plan.items)
        if self._connection_configuration_locked():
            self.controller.cancel_preflight_confirmation(result.task_id)
            self.render_state()
            return
        execution_request = self.controller.begin_execution(
            result.task_id,
            allow_warnings=allow_warnings,
        )
        if execution_request is None:
            self.controller.cancel_preflight_confirmation(result.task_id)
            self.render_state()
            return
        self.render_state()
        try:
            self.operation_runner.submit_execution(
                execution_request,
                self._execution_completed,
            )
        except Exception as exc:
            self._execution_completed(
                ExecutionWorkerResult(
                    execution_request.task_id,
                    execution_request.revision,
                    execution_request.plan.plan_id,
                    failure=WorkerFailure(type(exc).__name__, str(exc) or type(exc).__name__),
                )
            )

    def _execution_completed(self, result: ExecutionWorkerResult) -> None:
        if not self.controller.finish_execution(result):
            return
        refresh_context = (self.controller.input_revision, self.controller.naming_generation)
        self.render_state()
        execution = result.execution_result
        if result.failure is not None or execution is None or (
            execution.outcome is not TransactionOutcome.NO_OP
            and (
                execution.outcome is not TransactionOutcome.SUCCEEDED
                or rename_location_warning(execution)
            )
        ):
            self.dialog_service.show_execution_failure(
                self,
                execution,
                result.failure,
            )
        self._refresh_after_operation(result.task_id, *refresh_context)

    def _undo_requested(self) -> None:
        if self._connection_configuration_locked():
            return
        request = self.controller.begin_undo()
        if request is None:
            self.render_state()
            return
        self.render_state()
        try:
            self.operation_runner.submit_undo(request, self._undo_completed)
        except Exception as exc:
            self._undo_completed(
                UndoWorkerResult(
                    request.task_id,
                    request.revision,
                    request.transaction.transaction_id,
                    failure=WorkerFailure(type(exc).__name__, str(exc) or type(exc).__name__),
                )
            )

    def _undo_completed(self, result: UndoWorkerResult) -> None:
        if not self.controller.finish_undo(result):
            return
        refresh_context = (self.controller.input_revision, self.controller.naming_generation)
        self.render_state()
        undo = result.undo_result
        if (
            result.failure is not None
            or undo is None
            or undo.outcome is not UndoOutcome.SUCCEEDED
            or undo_location_warning(undo)
        ):
            self.dialog_service.show_undo_failure(
                self,
                undo,
                result.failure,
            )
        self._refresh_after_operation(result.task_id, *refresh_context)

    def closeEvent(self, event: QCloseEvent) -> None:
        # A failed selector SAVE can retain a draft without an open Manager.
        # Surface its existing discard/UNKNOWN UI instead of silently trapping
        # Close or bypassing the established all-owner close protocol.
        host = self.naming_host
        if (not self._close_in_progress and not self._exit_accepted and host is not None
                and host.dirty and host.session.state.pending is None and self.manager_dialog is None
                and self.controller.busy_task is BusyTask.NONE):
            self._manager_requested()
            event.ignore()
            return
        if self._exit_accepted:
            event.accept()
            return
        if self._close_in_progress:
            event.ignore()
            return
        self._close_in_progress = True
        try:
            if self.manager_dialog is not None and self.manager_dialog.close_in_progress:
                event.ignore()
                return
            owners = list(self.naming_close_owners)
            if self.manager_host is not None:
                owners.append(self.manager_host)
            checks = self._close_checks(owners)
            if any(check.pending for check in checks) or self.controller.busy_task is not BusyTask.NONE:
                if any(check.pending for check in checks):
                    commit_naming_close(*checks)
                event.ignore()
                if self.controller.busy_task is not BusyTask.NONE:
                    self.dialog_service.show_operation_in_progress(self, self.controller.busy_task)
                return
            dialog = self.manager_dialog
            if dialog is not None:
                dialog.reject()  # existing dirty/UNKNOWN consent, not direct Session bypass
                if self.manager_dialog is not None:
                    event.ignore()
                    return
            requirements = tuple((owner, owner.session.state.reconciliations) for owner in owners)
            unresolved = any(records for _, records in requirements)
            if unresolved and not self._confirm_unresolved_exit():
                event.ignore()
                return
            if (requirements != tuple((owner, owner.session.state.reconciliations) for owner in owners)
                    or self.controller.busy_task is not BusyTask.NONE
                    or owners != list(self.naming_close_owners) + ([self.manager_host] if self.manager_host else [])):
                event.ignore()
                return
            checks = self._close_checks(owners)
            if checks and not commit_naming_close(*checks, allow_unresolved=unresolved):
                event.ignore()
                return
            self._exit_accepted = True
            super().closeEvent(event)
        finally:
            self._close_in_progress = False
            if not self._exit_accepted and isValid(self):
                self.render_state()

    def _close_checks(self, owners):
        return tuple(owner.close_preflight(dialog=self.manager_dialog)
            if owner is self.manager_host and self.manager_dialog is not None else owner.close_preflight()
            for owner in owners)

    def _confirm_unresolved_exit(self):
        return QMessageBox.warning(self, "未解決的設定提交結果",
            "提交可能已發生；退出會遺失 in-memory reconciliation。仍要退出？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def start_naming_startup(self, *, catalog_path=None, runner=None):
        if self._exit_accepted or self._close_in_progress or self.naming_host is not None:
            raise RuntimeError("Naming owner unavailable")
        try:
            host = CatalogHost(self.controller, path=default_catalog_path() if catalog_path is None else catalog_path,
                               runner=runner or self._manager_runner)
            self.naming_host = self.manager_host = host
            host.changed.connect(self.render_state)
            host.start()
        except Exception as error:
            self.controller.set_naming_readiness(NamingReadiness.BLOCKED,
                                                 error=getattr(error, "code", str(error)))
        self.render_state()

    def _connection_configuration_locked(self):
        return self.manager_dialog is not None or (self.naming_host is not None and (
            self.naming_host.session.state.pending is not None or self.naming_host.importing))

    def _template_selection_available(self):
        host = self.naming_host
        return (not self._close_in_progress and not self._exit_accepted and host is not None
                and self.manager_dialog is None and host.terminal_owner_available and not host.importing
                and not host.dirty and not host.session.state.reconciliations
                and self.controller.busy_task is BusyTask.NONE and self.controller.naming_ready)

    def _manager_available(self):
        host = self.naming_host
        return (not self._close_in_progress and not self._exit_accepted and host is not None
                and not host._closing and self.manager_dialog is None
                and self.controller.busy_task is BusyTask.NONE)

    def _manager_requested(self):
        if not self._manager_available():
            return
        dialog = CatalogManagerDialog(self.manager_host, self)
        self.manager_dialog = dialog
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.finished.connect(self._manager_finished)
        dialog.open()
        self.render_state()

    def _template_selection_requested(self, index):
        if not self._template_selection_available():
            return
        template_id = self.template_selector.itemData(index)
        if template_id == self.naming_host.active.library.default_template_id:
            return
        original = (self.naming_host.active, self.controller.input_revision)
        if (self.controller.template_text != self.naming_host.active.library.resolve_template().template
                and not self._confirm_discard_working_text()):
            self.render_state()
            return
        # Modal confirmation may process events; recheck ownership/admission.
        if (not self._template_selection_available()
                or original != (self.naming_host.active, self.controller.input_revision)):
            return
        try:
            self.naming_host.select_default(template_id)
        except (ValueError, RuntimeError) as error:
            QMessageBox.warning(self, "範本未保存", str(error))
        self.render_state()

    def _render_template_selector(self):
        host = self.naming_host
        with QSignalBlocker(self.template_selector):
            self.template_selector.clear()
            if host is not None and host.active is not None:
                for entry in host.active.library.available_templates:
                    self.template_selector.addItem(entry.display_name, entry.id)
                self.template_selector.setCurrentIndex(
                    self.template_selector.findData(host.active.library.default_template_id))
            else:
                self.template_selector.setCurrentIndex(-1)
        self.template_selector.setEnabled(self._template_selection_available())

    def _render_working_format_status(self):
        observation = self.controller.catalog_configuration
        if observation is None:
            self.working_format_status.setText("命名設定尚未就緒；請開啟「管理命名設定…」。")
            return
        definition = observation.library.resolve_template()
        self.working_format_status.setText(
            f"範本：{definition.display_name}。" +
            ("工作格式與已保存範本一致。" if self.controller.template_text == definition.template else
             "工作格式已暫時修改；不會自動保存，下次啟動恢復已保存範本。"))

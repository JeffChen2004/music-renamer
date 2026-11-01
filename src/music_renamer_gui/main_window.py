"""Minimal Qt Widgets shell for Music Renamer."""

from __future__ import annotations

from pathlib import Path
from weakref import ref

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
from music_renamer_core.naming_library_store import LoadedNamingLibrary

from .alias_editor import ArtistAliasDialog
from .controller import ApplicationController, BusyTask, NamingReadiness, PreflightDisposition
from .naming_application import NamingApplicationHost, SelectionPhase
from .naming_binding import LoadedNamingBinding, MissingNamingBinding, NamingMode, default_naming_binding_path
from .naming_close import commit_naming_close
from .naming_session import Operation, Outcome
from .template_manager import TemplateManagerDialog, TemplateManagerHost
from .shared_library_dialog import SharedLibraryDialog
from .dialogs import DialogService, QtDialogService
from .extraction_editor import ExtractionSettingsDialog
from .format_editor import FilenameFormatEditor
from .preview_table import PreviewTableView
from .settings import (
    ArtistAliasSettingsWriter,
    ExtractionSettingsWriter,
    TitleCleanupSettingsWriter,
)
from .table_model import PreviewTableModel
from .title_cleanup_editor import TitleCleanupDialog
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
        alias_settings: ArtistAliasSettingsWriter | None = None,
        title_cleanup_settings: TitleCleanupSettingsWriter | None = None,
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
        self.alias_settings = alias_settings
        self.title_cleanup_settings = title_cleanup_settings
        self.extraction_settings = extraction_settings
        self.naming_host = None
        self.manager_host = None
        self.manager_dialog = None
        self.shared_library_dialog = None
        self._manager_runner = manager_runner
        self._manager_binding = None
        self._manager_notice = None
        self._last_manager_operation = None
        self._review_dispatching = False
        self._close_in_progress = False
        self._exit_accepted = False
        # Future Manager owners participate in the same nonblocking close policy.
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
            "此處只編輯當次工作文字，不修改 Shared Library 草稿或範本定義。"
            "若需永久保存，請在「管理範本與規則…」另行編輯範本並保存 Library；"
            "保存後仍需核對及採用。"
        )
        self.format_editor.layout().insertWidget(2, self.working_format_status)
        self.template_selector = QComboBox()
        self.template_selector.setObjectName("shared_template_selector")
        self.template_selector.setPlaceholderText("共享範本尚未啟用")
        self.manager_button = QPushButton("管理範本與規則…")
        self.shared_library_button = QPushButton("共享命名設定…")
        self.adopt_button = QPushButton("採用已核對的 Library…")
        self.template_selection_status = QLabel()
        self.template_selection_status.setWordWrap(True)
        self.template_edit = self.format_editor.template_edit
        self.template_validation_label = self.format_editor.validation_label
        self.scan_button = QPushButton("掃描 / 重新整理預覽")
        self.alias_button = QPushButton("藝人別名…")
        self.title_cleanup_button = QPushButton("標題清理…")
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
        selector_layout.addWidget(QLabel("共享範本："))
        selector_layout.addWidget(self.template_selector, stretch=1)
        selector_layout.addWidget(self.shared_library_button)
        selector_layout.addWidget(self.manager_button)
        selector_layout.addWidget(self.adopt_button)
        root_layout.addLayout(selector_layout)
        root_layout.addWidget(self.template_selection_status)

        template_layout = QHBoxLayout()
        template_layout.addWidget(self.format_editor, stretch=1)
        template_actions = QVBoxLayout()
        template_actions.addWidget(self.scan_button)
        template_actions.addWidget(self.alias_button)
        template_actions.addWidget(self.title_cleanup_button)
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
        self.shared_library_button.clicked.connect(self._shared_library_requested)
        self.adopt_button.clicked.connect(self._adoption_requested)
        self.scan_button.clicked.connect(self._preview_requested)
        self.alias_button.clicked.connect(self._artist_aliases_requested)
        self.title_cleanup_button.clicked.connect(self._title_cleanup_requested)
        self.extraction_button.clicked.connect(self._extraction_requested)
        self.rename_button.clicked.connect(self._rename_requested)
        self.undo_button.clicked.connect(self._undo_requested)
        self.render_state()

    def start_naming_startup(self, *, binding_path=None, runner=None) -> None:
        if self._exit_accepted or self._close_in_progress:
            raise RuntimeError("Window owner unavailable")
        if self.naming_host is not None:
            raise RuntimeError("Naming startup already started")
        self.controller.set_naming_readiness(NamingReadiness.PENDING)
        owner = ref(self)
        try:
            self.naming_host = NamingApplicationHost(
                self.controller,
                binding_path=default_naming_binding_path() if binding_path is None else binding_path,
                runner=runner,
                owner_current=lambda: owner() is not None and owner().naming_host is host_reference(),
            )
            host_reference = ref(self.naming_host)
            self.naming_close_owners.append(self.naming_host)
            self.naming_host.changed.connect(self.render_state)
            self.naming_host.start()
        except Exception as error:
            self.controller.set_naming_readiness(
                NamingReadiness.BLOCKED, error=getattr(error, "code", str(error)))
        self.render_state()

    def _local_naming_editable(self) -> bool:
        return self.controller.naming_readiness is NamingReadiness.LEGACY_READY

    def _connection_configuration_locked(self):
        if self.shared_library_dialog is not None:
            return True
        return (self.naming_host is not None and self.controller.naming_configuration is None
                and self.naming_host.connection_observation is not None)

    def _shared_library_available(self):
        host = self.naming_host
        if (not isValid(self) or self._exit_accepted or self._close_in_progress
                or self.shared_library_dialog is not None or self.manager_dialog is not None
                or host is None or not host.selection_owner_available
                or self.controller.naming_configuration is not None
                or self.controller.busy_task is not BusyTask.NONE):
            return False
        # Resume terminal/pending state without creating another operation owner.
        if host.connection_observation is not None or host.initialization_observation is not None:
            return True
        state, binding = host.session.state, host.session.state.binding
        return (self.controller.naming_readiness is NamingReadiness.LEGACY_READY
            and state.pending is None and not state.reconciliations
            and state.binding_draft is None and state.library_draft is None
            and (isinstance(binding, MissingNamingBinding) or isinstance(binding, LoadedNamingBinding)
                 and binding.binding.mode is NamingMode.LEGACY_LOCAL))

    def _shared_library_requested(self):
        if not self._shared_library_available():
            return
        dialog = SharedLibraryDialog(self.naming_host, self)
        self.shared_library_dialog = dialog
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.finished.connect(self._shared_library_finished)
        dialog.destroyed.connect(self._shared_library_destroyed)
        dialog.open()
        dialog.refresh()
        self.render_state()

    def _shared_library_finished(self, result):
        dialog = self.shared_library_dialog
        self.shared_library_dialog = None
        if dialog is not None and isValid(dialog):
            dialog.deleteLater()
        self.render_state()

    def _shared_library_destroyed(self):
        # A previous finished dialog may be destroyed after a new one opens.
        if self.shared_library_dialog is not None and not isValid(self.shared_library_dialog):
            self.shared_library_dialog = None
            if isValid(self) and not self._exit_accepted:
                self.render_state()

    def render_state(self) -> None:
        ui_state = self.controller.derive_ui_state()
        connection_open = self.shared_library_dialog is not None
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

        self.browse_button.setEnabled(ui_state.browse_enabled and not connection_open)
        self.scan_button.setEnabled(ui_state.scan_enabled and not connection_open)
        self.rename_button.setEnabled(ui_state.rename_enabled and not connection_open)
        self.undo_button.setEnabled(ui_state.undo_enabled and not connection_open)
        if self.controller.busy_task is not BusyTask.NONE:
            undo_status = ui_state.busy_message + "目前暫不可復原。"
        elif connection_open:
            undo_status = "共享命名設定視窗開啟中；目前暫不可復原。"
        elif ui_state.undo_enabled:
            undo_status = "目前可復原最近一次成功改名；執行前仍須通過檔案狀態檢查。"
        else:
            undo_status = "目前沒有可復原操作。"
        self.undo_scope_label.setText(
            undo_status + "\n僅能復原本次啟動、目前資料夾最近一次成功改名；"
            "切換資料夾或關閉程式後無法復原。"
        )
        self.alias_button.setEnabled(
            not configuration_locked and self._local_naming_editable() and ui_state.alias_editor_enabled and self.alias_settings is not None
        )
        self.alias_button.setToolTip(
            "共享／未就緒命名設定不可透過本機編輯器修改。"
            if not self._local_naming_editable() else ""
            if self.alias_settings is not None
            else "藝人別名設定目前無法使用。"
        )
        self.title_cleanup_button.setEnabled(
            not configuration_locked and self._local_naming_editable() and ui_state.alias_editor_enabled
            and self.title_cleanup_settings is not None
        )
        self.title_cleanup_button.setToolTip(
            "共享／未就緒命名設定不可透過本機編輯器修改。"
            if not self._local_naming_editable() else ""
            if self.title_cleanup_settings is not None
            else "標題清理設定目前無法使用。"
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
            "命名設定無法使用：" + self.controller.naming_error
            if self.controller.naming_error else "本機命名設定已就緒"
        )
        self._render_template_selector()
        self.manager_button.setEnabled(self._manager_available())
        self.shared_library_button.setEnabled(self._shared_library_available())
        self.adopt_button.setEnabled(self._adoption_available())
        self._check_manager_context()
        self._drain_manager_review()

    def _render_working_format_status(self) -> None:
        configuration = self.controller.naming_configuration
        if configuration is not None:
            # Compare only with the committed configuration actually activated;
            # newer Session observations, reviews and Manager drafts are separate.
            definition = configuration.library.library.resolve_template(
                configuration.binding.binding.selected_template_id)
            selected = f"「{definition.display_name}」（{definition.id}）"
            text = (
                f"工作格式：與已啟用範本{selected}一致；編輯不會自動保存至共享範本。"
                if self.controller.template_text == definition.template else
                f"工作格式：已修改，與已啟用範本{selected}不同；"
                "僅本次使用，不會自動保存至共享範本。"
            )
            if self.controller.naming_readiness is not NamingReadiness.SHARED_READY:
                text = "命名來源尚未就緒；仍以上次已啟用範本比較。" + text
        elif self.controller.naming_readiness is NamingReadiness.LEGACY_READY:
            text = "工作格式：僅本次使用，不會自動保存；下次啟動不會還原此處修改。"
        else:
            text = ("工作格式：仍為本次工作文字；命名來源尚未就緒，共享範本尚未採用。"
                    "保存連接不會保存工作格式。")
        self.working_format_status.setText(text)

    def _template_selection_available(self) -> bool:
        if (self._close_in_progress or self._exit_accepted or self.shared_library_dialog is not None or self.manager_dialog is not None
                or self._manager_notice is not None or (self.manager_host is not None
                    and (self.manager_host.session.state.pending is not None
                         or self.manager_host.session.state.reconciliations))):
            return False
        host, active = self.naming_host, self.controller.naming_configuration
        if (not isValid(self) or host is None or not host.selection_owner_available or active is None
                or self.controller.naming_readiness is not NamingReadiness.SHARED_READY
                or self.controller.busy_task is not BusyTask.NONE):
            return False
        view, state = host.selection_observation, host.session.state
        draft = state.binding_draft
        return (view.pending is None and not view.unresolved
                and view.phase not in (SelectionPhase.SAVING,
                    SelectionPhase.RELOADING_LIBRARY, SelectionPhase.READING_BINDING)
                and state.binding == active.binding and state.library == active.library
                and (draft is None or (draft.binding == state.binding.binding
                                      and draft.base == state.binding)))

    def _render_template_selector(self) -> None:
        host = self.naming_host
        blocker = QSignalBlocker(self.template_selector)
        self.template_selector.clear()
        if host is None:
            self.template_selector.setCurrentIndex(-1)
            self.template_selector.setEnabled(False)
            self.template_selection_status.setText(
                "本機模式；共享範本未啟用。"
                if self.controller.naming_readiness is NamingReadiness.LEGACY_READY
                else "共享範本來源尚未就緒。")
            return
        view = host.selection_observation
        library = host.session.state.library
        if isinstance(library, LoadedNamingLibrary):
            for definition in library.library.available_templates:
                kind = "內建" if definition.id.startswith("builtin.") else "自訂"
                self.template_selector.addItem(f"{kind} · {definition.display_name}", definition.id)
        self.template_selector.setCurrentIndex(
            self.template_selector.findData(view.active_selected_id)
            if view.active_selected_id is not None else -1)
        del blocker
        self.template_selector.setEnabled(self._template_selection_available())
        phases = {
            SelectionPhase.SAVING: "正在保存選取；尚未啟用。",
            SelectionPhase.RELOADING_LIBRARY: "正在重新載入共享來源；尚未啟用。",
            SelectionPhase.READING_BINDING: "正在核對來源；尚未採用。",
            SelectionPhase.REVIEW_READY: "來源已核對；尚未採用。",
            SelectionPhase.BLOCKED: "範本切換未完成；請核對來源，不會自動重試。",
            SelectionPhase.OBSOLETE: "操作已過時；未啟用過時結果。",
            SelectionPhase.ACTIVATED: "範本已啟用。" if self.controller.naming_ready
                else "已記錄啟用結果；目前命名來源未就緒。",
        }
        lines = [f"已儲存：{view.persisted_selected_id or '—'}　"
                 f"候選：{view.candidate_id or '—'}　目前啟用：{view.active_selected_id or '—'}"]
        if view.phase in phases:
            lines.append(phases[view.phase])
        if view.committed_save and view.persisted_selected_id != view.active_selected_id:
            lines.append("選取已保存，但目前啟用的範本不同。")
        if view.failure:
            lines.append(f"{view.failure.code}（{view.failure.operation}）")
        if view.unresolved:
            lines.append("有未解決的 stale／UNKNOWN 結果；需明確核對，不會重送寫入。")
        self.template_selection_status.setText("\n".join(lines))

    def _manager_available(self):
        return self.manager_dialog is None and self._template_selection_available()

    def _manager_requested(self):
        if not self._manager_available():
            return
        app = self.naming_host
        binding = app.session.state.binding
        if not isinstance(binding, LoadedNamingBinding) or binding.binding.mode is not NamingMode.SHARED:
            return
        try:
            if self.manager_host is None:
                self.manager_host = TemplateManagerHost(
                    library_path=app.session.state.library.token.path,
                    binding_path=app.session.binding_path,
                    protected_template_ids=(binding.binding.selected_template_id,),
                    runner=self._manager_runner)
                self.manager_host.terminal.connect(self._manager_terminal)
                self.manager_host.changed.connect(self.render_state)
            if self.manager_host.session.state.library_path != app.session.state.library.token.path:
                raise RuntimeError("Manager resource changed; restart required")
            self._manager_binding = binding
            self.manager_host.protected_template_ids = (binding.binding.selected_template_id,)
            app.register_template_manager(self.manager_host)
            dialog = TemplateManagerDialog(self.manager_host, self)
            self.manager_dialog = dialog
            dialog.setWindowModality(Qt.WindowModality.WindowModal)
            dialog.finished.connect(self._manager_finished)
            dialog.open()
            self.manager_host.reload()
        except (ValueError, RuntimeError) as error:
            QMessageBox.warning(self, "無法開啟管理範本", str(error))
        self.render_state()

    def _manager_finished(self, result):
        dialog = self.manager_dialog
        self.manager_dialog = None
        if dialog is not None and isValid(dialog):
            dialog.deleteLater()
        self.render_state()

    def _check_manager_context(self):
        manager, app = self.manager_host, self.naming_host
        if manager is None or app is None:
            return
        binding = app.session.state.binding
        valid = (isinstance(binding, LoadedNamingBinding) and binding == self._manager_binding
                 and app.selection_owner_available
                 and Path(binding.binding.library_path) == manager.session.state.library_path
                 and not app.session.state.reconciliations)
        protection = (binding.binding.selected_template_id,) if valid else None
        if manager.protected_template_ids != protection:
            manager.protected_template_ids = protection
            if self.manager_dialog is not None and isValid(self.manager_dialog):
                self.manager_dialog.refresh()

    def _manager_terminal(self, notice):
        manager = self.manager_host
        if (self._exit_accepted or manager is None or not manager.owns_terminal_notice(notice)
                or notice.operation is not Operation.SAVE or self.naming_host is None
                or not self.naming_host.manager_notice_current(notice)):
            return
        if notice.outcome is not Outcome.COMMITTED:
            if notice.outcome is Outcome.UNKNOWN or (notice.result.failure and
                    notice.result.failure.code == "stale_save"):
                self.naming_host.block("manager_" + notice.result.failure.code)
            return
        if notice.operation_id == self._last_manager_operation:
            return
        self._manager_notice = notice  # one bounded UI intent, not another outcome history
        self._drain_manager_review()

    def _drain_manager_review(self):
        app = self.naming_host
        if (self._review_dispatching or self._close_in_progress or self._exit_accepted
                or self._manager_notice is None or app is None or app.session.state.pending is not None):
            return
        notice = self._manager_notice
        self._manager_notice = None
        self._last_manager_operation = notice.operation_id
        self._review_dispatching = True
        try:
            app.review_committed_library_change(notice)
        except (ValueError, RuntimeError) as error:
            # A rejected/obsolete notice does not own newer Controller state.
            self.statusBar().showMessage("Library 核對未開始：" + getattr(error, "code", str(error)))
        finally:
            self._review_dispatching = False

    def _adoption_available(self):
        app, manager = self.naming_host, self.manager_host
        return (not self._close_in_progress and not self._exit_accepted and app is not None
                and app.selection_owner_available and app.session.state.pending is None
                and app.reviewed_library is not None and self._manager_notice is None
                and self.controller.busy_task is BusyTask.NONE
                and (manager is None or (manager.session.state.pending is None
                                        and not manager.session.state.reconciliations)))

    def _confirm_adoption(self, dirty):
        box = QMessageBox(self)
        box.setWindowTitle("採用已核對的共享 Library")
        box.setText("Library 已保存並核對；是否採用新版命名設定？")
        adopt = box.addButton("放棄工作格式並採用新版" if dirty else "採用新版", QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("暫不採用，保留工作格式", QMessageBox.ButtonRole.ActionRole)
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return "adopt" if box.clickedButton() is adopt else "later" if box.clickedButton() is later else "cancel"

    def _adoption_requested(self):
        if not self._adoption_available():
            return
        app, controller = self.naming_host, self.controller
        observation = app.reviewed_library
        intent = app.selection_observation.intent_id
        checkpoint = (controller.input_revision, controller.naming_generation, controller.naming_configuration,
                      app.session.state, self.manager_host)
        dirty = controller.template_text != controller.naming_configuration.validated_values()[0]
        if self._confirm_adoption(dirty) != "adopt":
            return
        if (not isValid(self) or self.naming_host is not app or self.controller is not controller
                or not self._adoption_available() or app.reviewed_library is not observation
                or app.selection_observation.intent_id != intent
                or checkpoint != (controller.input_revision, controller.naming_generation,
                    controller.naming_configuration, app.session.state, self.manager_host)):
            return
        try:
            app.adopt_selection_sources(intent, discard_working_text=dirty)
        except (ValueError, RuntimeError) as error:
            QMessageBox.warning(self, "無法採用", getattr(error, "code", str(error)))
        self.render_state()

    def _confirm_discard_working_text(self) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("切換共享範本")
        box.setText("放棄未保存工作格式並切換範本？")
        box.setInformativeText("工作格式不會保存至共享 Library。")
        discard = box.addButton("放棄未保存工作格式", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is discard

    def _template_selection_requested(self, index: int) -> None:
        if not isValid(self):
            return
        if not self._template_selection_available() or not 0 <= index < self.template_selector.count():
            self.render_state()
            return
        host, active = self.naming_host, self.controller.naming_configuration
        template_id = self.template_selector.itemData(index)
        if template_id == active.binding.binding.selected_template_id:
            self.render_state()
            return
        revision, generation = self.controller.input_revision, self.controller.naming_generation
        controller = self.controller
        working_text = controller.template_text
        restore = None
        try:
            # Resolve by stable ID with the formal catalog, never by label text.
            active.library.library.resolve_template(template_id)
            clean_text = active.validated_values()[0]
            if self.controller.template_text != clean_text:
                if not self._confirm_discard_working_text():
                    if isValid(self):
                        self.render_state()
                    return
                # Modal confirmation can process events. Consent does not grant
                # authority over newer inputs, sources, ownership or media work.
                if not isValid(self):
                    return
                if (self.controller is not controller or self.naming_host is not host
                        or not self._template_selection_available()
                        or self.controller.naming_configuration != active
                        or (revision, generation) != (self.controller.input_revision,
                                                     self.controller.naming_generation)):
                    self.render_state()
                    return
                self.controller.set_template_text(clean_text)  # Explicit discard only.
                restore = (controller.input_revision, controller.naming_generation,
                           host.selection_observation.intent_id, host.session.state)
            host.request_template_selection(template_id)
        except (ValueError, RuntimeError) as error:
            if not isValid(self):
                return
            # A pre-admission rejection is not a failed admitted write. Restore
            # only our own temporary text, never a newer input/source or intent.
            if (restore is not None and self.controller is controller and self.naming_host is host
                    and isValid(host) and controller.naming_configuration == active
                    and controller.template_text == clean_text
                    and controller.input_revision == restore[0]
                    and (controller.naming_generation == restore[1]
                         or controller.naming_readiness in (NamingReadiness.PENDING, NamingReadiness.BLOCKED))
                    and host.selection_observation.intent_id == restore[2]
                    and host.session.state == restore[3]
                    and host.session.state.pending is None):
                # A newly closed gate may advance naming generation without
                # changing inputs/sources. Keep that gate/generation; only undo
                # our temporary text, never restore plan/preflight state.
                controller.set_template_text(working_text)
            QMessageBox.warning(self, "無法切換範本", getattr(error, "code", str(error)))
        if isValid(self):
            self.render_state()

    def _browse_folder(self) -> None:
        if self.shared_library_dialog is not None:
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

    def _artist_aliases_requested(self) -> None:
        if self._connection_configuration_locked():
            return
        if not self._local_naming_editable() or self.alias_settings is None:
            return
        dialog = ArtistAliasDialog(
            self.controller.artist_alias_rules,
            self.alias_settings,
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.saved_rules is None:
            return
        had_warning = self.controller.settings_warning_details is not None
        changed = self.controller.set_artist_alias_rules(dialog.saved_rules)
        self.controller.clear_settings_warning()
        if not changed and had_warning:
            self.controller.batch_message = "藝人別名已儲存。"
        self.render_state()

    def _title_cleanup_requested(self) -> None:
        if self._connection_configuration_locked():
            return
        if not self._local_naming_editable() or self.title_cleanup_settings is None:
            return
        dialog = TitleCleanupDialog(
            self.controller.title_cleanup_rules,
            self.title_cleanup_settings,
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.saved_rules is None:
            return
        had_warning = self.controller.settings_warning_details is not None
        changed = self.controller.set_title_cleanup_rules(dialog.saved_rules)
        self.controller.clear_settings_warning()
        if not changed and had_warning:
            self.controller.batch_message = "標題清理設定已儲存。"
        self.render_state()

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

    def _start_scan(self, *, preserve_message: bool = False) -> None:
        if self.shared_library_dialog is not None:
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
        self.controller.finish_scan(result)
        self.render_state()

    def _rename_requested(self) -> None:
        if self.shared_library_dialog is not None:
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
        if self.shared_library_dialog is not None:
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
        self.render_state()
        execution = result.execution_result
        if result.failure is not None or (
            execution is not None
            and execution.outcome
            not in (TransactionOutcome.SUCCEEDED, TransactionOutcome.NO_OP)
        ):
            self.dialog_service.show_execution_failure(
                self,
                execution,
                result.failure,
            )
        self._start_scan(preserve_message=True)

    def _undo_requested(self) -> None:
        if self.shared_library_dialog is not None:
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
        self.render_state()
        undo = result.undo_result
        if result.failure is not None or (
            undo is not None and undo.outcome is not UndoOutcome.SUCCEEDED
        ):
            self.dialog_service.show_undo_failure(
                self,
                undo,
                result.failure,
            )
        self._start_scan(preserve_message=True)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._exit_accepted:
            event.accept()
            return
        if self._close_in_progress:
            event.ignore()
            return
        self._close_in_progress = True
        try:
            connection = self.shared_library_dialog
            if connection is not None and connection.close_in_progress:
                connection.invalidate_confirmation()
                event.ignore()
                return
            if self.manager_dialog is not None and self.manager_dialog.close_in_progress:
                event.ignore()
                return
            owners = list(self.naming_close_owners)
            if self.manager_host is not None:
                owners.append(self.manager_host)
            checks = self._close_checks(owners)
            if any(check.pending or check.admitting or check.media_busy for check in checks) or self.controller.busy_task is not BusyTask.NONE:
                if checks:
                    commit_naming_close(*checks)
                event.ignore()
                if self.controller.busy_task is not BusyTask.NONE:
                    self.dialog_service.show_operation_in_progress(self, self.controller.busy_task)
                return
            dialog = self.manager_dialog
            if connection is not None:
                connection.reject()
                if self.shared_library_dialog is not None:
                    event.ignore()
                    return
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

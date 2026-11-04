"""Renamer-owned Catalog. One Store/Session owns naming; no Binding IO."""
from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from weakref import ref

from shiboken6 import isValid

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QInputDialog, QLabel, QPushButton, QToolButton

from music_renamer_core.naming_library import (
    NamingLibrary, LegacyNamingSource, convert_legacy_naming_settings,
)
from music_renamer_core.naming_library_store import (
    NamingLibraryStore, LoadedNamingLibrary, MissingNamingLibrary, LibraryToken,
)
from .controller import BusyTask, NamingReadiness
from .naming_session import NamingSessionError, Operation, Outcome
from .naming_store_runner import ThreadPoolStoreRunner
from .settings import default_settings_path
from .template_manager import TemplateManagerHost, TemplateManagerDialog


def default_catalog_path() -> Path:
    return default_settings_path().with_name("naming-settings.json")


def _import_dialog_destroyed(owner_ref, dialog_ref):
    owner = owner_ref() if owner_ref else None
    if owner is not None and isValid(owner) and owner.manager_dialog is dialog_ref():
        owner.manager_dialog = None
        if not owner._exit_accepted:
            owner.render_state()


def _deliver_import_terminal(host, reader, dialog_ref, owner_ref, notice):
    """Terminal cleanup belongs to the long-lived owner, not a Qt view."""
    if (not isValid(host) or not isValid(reader) or host.import_reader is not reader
            or not reader.owns_terminal_notice(notice)):
        return
    dialog, owner = dialog_ref(), owner_ref() if owner_ref else None
    if (dialog is None or not isValid(dialog) or owner is None or not isValid(owner)
            or owner._exit_accepted or owner.manager_dialog is not dialog
            or host._closing or dialog._close_accepted):
        host.importing = False
        if not host._closing:
            host.changed.emit()
        return
    dialog._finish_import(reader, notice)


class LegacyImportReader:
    """Read-only conversion in the existing background runner; never writes a source."""
    def __init__(self, path):
        self.path = path

    def load(self):
        raw = self.path.read_bytes()
        library = convert_legacy_naming_settings(
            raw.decode("utf-8"), LegacyNamingSource.MUSIC_RENAMER).library
        return LoadedNamingLibrary(library, LibraryToken(
            self.path, library.revision, hashlib.sha256(raw).hexdigest()))


class CatalogHost(TemplateManagerHost):
    def __init__(self, controller, *, path, runner=None):
        super().__init__(library_path=path, runner=runner)
        self.controller = controller
        self.active = None
        self.import_reader = None
        self.importing = False
        self._started = False
        self.terminal.connect(self._activate_terminal)

    def _idle(self):
        super()._idle()
        if self.importing:
            raise NamingSessionError("import_pending")
        if self.controller.busy_task is not BusyTask.NONE:
            raise NamingSessionError("media_busy")

    def start(self):
        if self._started:
            raise NamingSessionError("already_started")
        self._started = True
        self.controller.set_naming_readiness(NamingReadiness.PENDING)
        self.reload()

    def _activate_terminal(self, notice):
        if not self.owns_terminal_notice(notice) or not self.last_result_current or self._closing:
            return
        result = notice.result
        state = self.session.state
        if result.failure or state.reconciliations:
            self.controller.set_naming_readiness(NamingReadiness.BLOCKED,
                error=result.failure.code if result.failure else "reconciliation_required")
        elif isinstance(state.library, LoadedNamingLibrary) and (
                result.outcome is Outcome.COMMITTED or
                result.request.operation is Operation.LOAD and not self.dirty):
            self.activate_loaded()
        elif isinstance(state.library, MissingNamingLibrary):
            self.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="catalog_setup_required")

    def activate_loaded(self):
        self._idle()
        state = self.session.state
        if state.reconciliations or self.dirty or not isinstance(state.library, LoadedNamingLibrary):
            raise NamingSessionError("confirmed_catalog_required")
        self.controller.apply_catalog_configuration(state.library)
        self.active = state.library

    def use_loaded_library(self):
        # UNKNOWN readback never becomes historical COMMITTED. Explicit adoption
        # only accepts the current observed configuration after reconciliation.
        super().use_loaded_library()
        self.activate_loaded()
        self.changed.emit()

    def initialize(self, candidate: NamingLibrary):
        self._idle()
        if self.dirty or self.session.state.reconciliations:
            raise NamingSessionError("draft_present")
        if not isinstance(self.session.state.library, MissingNamingLibrary):
            raise NamingSessionError("missing_observation_required")
        self.session.set_library_draft(replace(candidate, revision=0))
        return self._after_dispatch(self.session.initialize_library())

    def select_default(self, template_id):
        library = self._draft()
        if self.dirty or self.session.state.reconciliations:
            raise NamingSessionError("unsaved_catalog")
        library.resolve_template(template_id)  # missing IDs never fall back
        self._apply(replace(library, default_template_id=template_id))
        return self.save()

    @property
    def status_text(self):
        if self.session.state.pending is not None:
            return "正在讀取／保存命名設定；尚未套用新配置。"
        if self.session.state.reconciliations:
            return "設定提交需核對（stale／UNKNOWN）；請在管理器重新讀取並明確採用結果。"
        if self.controller.naming_error:
            return "命名設定未就緒：" + self.controller.naming_error
        return "命名設定已就緒。" if self.active else "請建立或匯入命名設定。"


class CatalogManagerDialog(TemplateManagerDialog):
    """Reuse all three editor forms and their dirty/close/reconciliation guards."""
    def __init__(self, host, parent=None, *, ask=None):
        self._import_cancelled = False
        self._import_error = None
        super().__init__(host, parent, ask=ask)
        owner_ref, dialog_ref = ref(parent) if parent is not None else None, ref(self)
        self.destroyed.connect(lambda: _import_dialog_destroyed(owner_ref, dialog_ref))
        self.setWindowTitle("管理命名設定")
        self.save_button.setText("保存變更")
        self.apply_button.hide()
        self.draft_label.hide()
        self.details_button = QToolButton(self)
        self.details_button.setText("詳細資訊與重新讀取")
        self.details_button.setCheckable(True)
        self.details_button.toggled.connect(self._update_actions)
        recovery = QHBoxLayout()
        recovery.addWidget(self.details_button)
        for button in (self.reload_button, self.reset_button, self.delivery_button):
            self.layout().removeWidget(button)
            recovery.addWidget(button)
        recovery.addStretch()
        self.layout().insertLayout(self.layout().count() - 1, recovery)
        self.diagnostics_label = QLabel()
        self.diagnostics_label.setTextFormat(Qt.TextFormat.PlainText)
        self.diagnostics_label.setWordWrap(True)
        self.layout().insertWidget(self.layout().count() - 1, self.diagnostics_label)
        self.layout().itemAt(0).widget().setText(
            "管理檔名範本、藝人別名與標題清理；確認保存成功後才套用。標題擷取另行設定。")
        self.setup_hint = QLabel("首次使用請建立預設設定，或明確匯入一種舊來源。原始檔不會被改寫。")
        self.layout().insertWidget(1, self.setup_hint)
        row = QHBoxLayout()
        self.setup_buttons = []
        for label, action in (("建立預設設定", self._initialize_defaults),
                              ("匯入舊本機設定…", lambda: self._import(True)),
                              ("匯入舊 Shared Library…", lambda: self._import(False))):
            button = QPushButton(label)
            button.clicked.connect(action)
            row.addWidget(button)
            self.setup_buttons.append(button)
        self.layout().insertLayout(2, row)
        self.refresh()

    def refresh(self):
        super().refresh()
        if not hasattr(self, "setup_buttons"):
            return
        missing = isinstance(self.host.session.state.library, MissingNamingLibrary)
        self.setup_hint.setVisible(missing)
        for button in self.setup_buttons:
            button.setVisible(missing)
            button.setEnabled(missing and self.host.terminal_owner_available and not self.host.importing
                              and not self.close_in_progress and not self.host.dirty)

    def _update_actions(self):
        super()._update_actions()
        if not hasattr(self, "details_button"):
            return
        state = self.host.session.state
        details = self.details_button.isChecked()
        reconcile = bool(state.reconciliations)
        available = (self.host.terminal_owner_available and not self.close_in_progress
                     and not self.host.importing and self.host.controller.busy_task is BusyTask.NONE)
        self.draft_label.setVisible(details)
        diagnostics = self.status_label.toolTip()
        self.diagnostics_label.setText(diagnostics)
        self.diagnostics_label.setVisible(details and bool(diagnostics))
        self.reload_button.setText("讀取目前已保存的設定" if reconcile else "重新讀取")
        self.reload_button.setEnabled(self.reload_button.isEnabled() and available)
        self.reload_button.setVisible((details or reconcile) and self.host.undelivered_result is None)
        self.reset_button.setVisible((details or reconcile) and available and self.reset_button.isEnabled()
                                     and self.host.undelivered_result is None)
        self.delivery_button.setText("接收已完成的結果")
        self.delivery_button.setVisible(self.delivery_button.isEnabled())

    def _render_status(self):
        super()._render_status()
        state, result = self.host.session.state, self.host.last_result
        if self.host.delivery_failure:
            message = "無法確認結果，請接收已完成的結果。"
        elif state.pending is not None:
            if state.cancellation_requested:
                message = "已請求取消，正在等待操作結果。"
            elif state.pending.operation is Operation.SAVE:
                message = "正在保存。"
            else:
                message = "正在處理命名設定。"
        elif self._validation_feedback is not None:
            return
        elif state.reconciliations:
            readback_current = all(item.observed == state.library
                                   for item in state.reconciliations)
            if result is not None and result.request.reconciliation and result.failure is not None:
                message = "無法確認目前已保存的設定。可重新檢查或關閉。"
            elif readback_current and isinstance(state.library, MissingNamingLibrary):
                message = ("已完成檢查，目前沒有可採用的命名設定。"
                           "先前建立設定的結果仍未核對完成，無法直接重新建立。可重新檢查或關閉。")
            elif readback_current and isinstance(state.library, LoadedNamingLibrary):
                message = "設定需要核對。已讀取目前設定，請決定是否採用。"
            else:
                message = "設定需要核對。請先讀取目前已保存的設定，再決定是否採用。"
        elif result is not None and result.failure is not None:
            if result.request.operation is Operation.SAVE and result.outcome is Outcome.NOT_COMMITTED:
                message = "保存失敗，修改仍保留。"
            else:
                message = "無法完成命名設定操作，請檢查詳細資訊。"
        elif self.host.importing:
            message = ("已請求取消匯入，等待背景操作的最終結果。" if self._import_cancelled else
                       "正在唯讀驗證匯入來源；尚未建立命名設定。")
        elif self._import_error:
            message = self._import_error
        elif self.host.dirty or self.form_dirty:
            message = "有未保存的修改。"
        elif isinstance(state.library, MissingNamingLibrary):
            message = "尚未建立命名設定；取消會保留此狀態，不自動建立或回退。"
        elif self._selection_missing:
            return
        elif (result and result.outcome is Outcome.COMMITTED and self.host.last_result_current
              and isinstance(state.library, LoadedNamingLibrary)
              and result.observation == state.library == self.host.active
              and self.host.controller.catalog_configuration == state.library
              and self.host.controller.naming_ready):
            message = ("已保存並套用。" if
                       self.host.controller.template_text == state.library.library.resolve_template().template else
                       "已保存命名設定；當次工作格式另有臨時修改。")
        elif isinstance(state.library, LoadedNamingLibrary):
            message = "已載入設定。"
        else:
            return
        details = self.status_label.toolTip()
        if self.host.delivery_failure or state.pending is not None or (
                result is not None and result.failure is not None):
            details = "\n".join(filter(None, (self.status_label.text(), details)))
        if state.reconciliations:
            reconciliation_details = [
                f"{item.result.request.operation.name}: {item.result.outcome.name}"
                + (f" ({item.result.failure.code})" if item.result.failure else "")
                + (f" · {type(item.observed).__name__}" if item.observed is not None else "")
                for item in state.reconciliations
            ]
            details = "\n".join(filter(None, (details, *reconciliation_details)))
        self.status_label.setText(message)
        self.status_label.setToolTip(details)

    def _form_edited(self, *args):
        super()._form_edited(*args)
        self._render_status()
        self._update_actions()

    def _editable(self):
        return super()._editable() and not self.host.importing

    def _initialize_defaults(self):
        if (self.close_in_progress or self.host.importing or self.host.dirty
                or not self.host.terminal_owner_available):
            return
        self._import_error = None
        self._run(lambda: self.host.initialize(NamingLibrary()))

    def _import(self, legacy):
        if (self.close_in_progress or self.host.importing or self.host.dirty
                or not self.host.terminal_owner_available
                or not isinstance(self.host.session.state.library, MissingNamingLibrary)):
            return
        # Keep ownership across modal picker/confirmation event loops.
        self.host.importing = True
        self.refresh()
        try:
            path, _ = QFileDialog.getOpenFileName(self, "選擇舊本機設定" if legacy else "選擇 Shared Library",
                                                 "", "JSON (*.json)")
            if not path:
                self.host.importing = False
                self.refresh()
                return
            if self.close_in_progress or self.host._closing:
                self.host.importing = False
                return
            self.host.importing = False
            self.begin_import(Path(path), legacy=legacy)
        except Exception as error:
            # Session retains pending for ambiguous submission. A thrown submit
            # is not evidence of definite rejection or completion.
            reader = self.host.import_reader
            pending = reader is not None and reader.session.state.pending is not None
            self.host.importing = pending
            if pending:
                self._import_cancelled = True
            if isValid(self):
                self._error(error)
                self._import_error = self.status_label.text()
                self.refresh()

    def begin_import(self, path, *, legacy, runner=None):
        """Explicit read-only source load; initialization requires a second confirmation."""
        host = self.host
        if (self.close_in_progress or host._closing or host.dirty or host.importing
                or not host.terminal_owner_available
                or not isinstance(host.session.state.library, MissingNamingLibrary)):
            raise NamingSessionError("missing_observation_required")
        if not path.is_absolute() or path == host.session.state.library_path:
            raise NamingSessionError("invalid_import_path")
        host.importing = True
        self._import_cancelled = False
        self._import_error = None
        reader = TemplateManagerHost(library_path=path, runner=runner or ThreadPoolStoreRunner(
                library_factory=LegacyImportReader if legacy else NamingLibraryStore))
        host.import_reader = reader
        # Retain read owner for MainWindow's existing all-owner close protocol.
        self.parent().naming_close_owners.append(reader)
        dialog_ref, owner_ref = ref(self), ref(self.parent())
        reader.terminal.connect(lambda notice: QTimer.singleShot(0, lambda:
            _deliver_import_terminal(host, reader, dialog_ref, owner_ref, notice)))
        reader.reload()
        self.refresh()

    def _finish_import(self, reader, notice):
        host = self.host
        try:
            if (not isValid(self) or host.import_reader is not reader or self.close_in_progress or host._closing
                    or not host.importing or not reader.owns_terminal_notice(notice)):
                return
            if self._import_cancelled:
                self._import_error = "匯入已取消；未建立命名設定。"
                return
            result = notice.result
            if result.failure or not isinstance(result.observation, LoadedNamingLibrary):
                raise NamingSessionError(result.failure.code if result.failure else "import_missing")
            library = result.observation.library
            definitions = library.available_templates
            labels = [f"{entry.display_name} ({entry.id})" for entry in definitions]
            # Explicit selection, even for a source with a default: no Binding
            # selected ID is guessed or silently copied from another source.
            selected, ok = QInputDialog.getItem(self, "確認匯入", "選擇新 Catalog 的預設範本：",
                                               labels, -1, False)
            if not ok or selected not in labels:
                return
            if (not isValid(self) or host.import_reader is not reader or self.close_in_progress or host._closing
                    or not host.importing or self._import_cancelled or reader.session.state.library != result.observation
                    or not isinstance(host.session.state.library, MissingNamingLibrary)):
                return
            candidate = replace(library, revision=0, default_template_id=definitions[labels.index(selected)].id)
            host.importing = False
            host.initialize(candidate)
        except Exception as error:
            if isValid(self):
                self._error(error)
                self._import_error = self.status_label.text()
        finally:
            if host.import_reader is reader:
                host.importing = False
            if isValid(self):
                self.refresh()
            if isValid(host) and not host._closing:
                host.changed.emit()

    def done(self, result):
        if self.host.importing:
            reader = self.host.import_reader
            if reader and reader.session.state.pending:
                self._import_cancelled = True
                reader.session.cancel()
                self.status_label.setText("已請求取消匯入，等待唯讀操作結束。")
                return
            # Picker/confirmation owns the modal stack; do not close underneath.
            return
        super().done(result)

"""Lean production shell, reusing the established media and close handlers.

The old Shared orchestration remains available to its contract tests until
Stage 3. Production reuses its media shell without starting a Shared owner.
"""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QLabel, QMessageBox

from .catalog import CatalogHost, CatalogManagerDialog, default_catalog_path
from .controller import BusyTask, NamingReadiness
from .main_window import MainWindow


class CatalogMainWindow(MainWindow):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Remove only the obsolete presentation; no legacy Store/Host is started.
        for widget in (self.shared_library_button, self.adopt_button, self.alias_button,
                       self.title_cleanup_button, self.template_selection_status):
            widget.hide()
            widget.setParent(None)
        for label in self.centralWidget().findChildren(QLabel):
            if label.text() == "共享範本：":
                label.setText("範本：")
        self.template_selector.setObjectName("catalog_template_selector")
        self.template_selector.setPlaceholderText("命名設定尚未就緒")
        self.template_selector.setToolTip("選擇後保存為預設範本；工作格式的臨時編輯不會自動保存。")
        self.manager_button.setText("管理命名設定…")
        self.working_format_status.setToolTip(
            "工作格式僅供當次使用。若要永久保存，請在「管理命名設定…」編輯範本並保存。")
        self.render_state()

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

    def _local_naming_editable(self):
        return False

    def _shared_library_available(self):
        return False

    def _adoption_available(self):
        return False

    def _check_manager_context(self):
        pass  # No Binding/Adoption context in the Catalog owner.

    def _drain_manager_review(self):
        pass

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

    def _confirm_discard_working_text(self):
        return QMessageBox.question(self, "切換範本", "放棄當次工作格式，保存並使用所選範本？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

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

    def render_state(self):
        super().render_state()
        locked = self._connection_configuration_locked()
        if locked:
            for control in (self.browse_button, self.scan_button, self.rename_button, self.undo_button,
                            self.extraction_button):
                control.setEnabled(False)
        self.naming_status_label.setText(self.naming_host.status_text if self.naming_host else
            "命名設定未就緒：" + self.controller.naming_error if self.controller.naming_error else
            "命名設定尚未就緒。")

    def _browse_folder(self):
        if not self._connection_configuration_locked():
            super()._browse_folder()

    def _start_scan(self, **kwargs):
        if not self._connection_configuration_locked():
            super()._start_scan(**kwargs)

    def _rename_requested(self):
        if not self._connection_configuration_locked():
            super()._rename_requested()

    def _undo_requested(self):
        if not self._connection_configuration_locked():
            super()._undo_requested()

    def closeEvent(self, event):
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
        super().closeEvent(event)

"""Renamer-owned Catalog. One Store/Session owns naming; no Binding IO."""
from __future__ import annotations

from dataclasses import replace
from contextlib import contextmanager
from pathlib import Path
from weakref import ref
from uuid import uuid4
from unicodedata import normalize

from shiboken6 import isValid

from PySide6.QtCore import Qt, QTimer, QSignalBlocker, QThreadPool, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QToolButton

from music_renamer_core.naming_library import NamingLibrary, NamingLibraryError
from music_renamer_core.naming_library_store import (
    LoadedNamingLibrary, MissingNamingLibrary,
    NamingLibraryStoreError, default_naming_library_path,
)
from .controller import BusyTask, NamingReadiness
from .naming_export import NamingExportWorker
from .naming_import import NamingImportReader, NamingImportObservation
from .naming_session import NamingSessionError, Operation, Outcome
from .naming_store_runner import ThreadPoolStoreRunner
from .settings import ApplicationSettingsError, default_settings_path
from .template_manager import (TemplateManagerHost, TemplateManagerDialog,
                               LibraryEditValues, ManagerEditSnapshot, TemplateWorkingCopy)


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
        self._template_working = ()
        self._template_working_token = None
        self._template_working_generation = None
        self._history = []
        self._history_index = -1
        self._history_suspended = 0
        self._history_merge_key = None
        self._history_context = None
        self._history_commit = None
        self._import_cancelled = False
        self._import_error = None
        self._import_request = None
        self._exporting = False
        self._export_request = None
        self._export_result = None
        super().__init__(host, parent, ask=ask)
        owner_ref, dialog_ref = ref(parent) if parent is not None else None, ref(self)
        self.destroyed.connect(lambda: _import_dialog_destroyed(owner_ref, dialog_ref))
        self.setWindowTitle("管理命名設定")
        self.save_button.setText("保存變更")
        actions = self.layout().itemAt(self.layout().count() - 1).layout()
        self.undo_button = QPushButton("復原")
        self.redo_button = QPushButton("重做")
        self.undo_button.setToolTip("復原設定編輯；不影響主視窗的檔案復原。")
        self.redo_button.setToolTip("重做設定編輯；不影響主視窗的檔案復原。")
        self.undo_button.clicked.connect(self.undo_edit)
        self.redo_button.clicked.connect(self.redo_edit)
        actions.insertWidget(0, self.undo_button)
        actions.insertWidget(1, self.redo_button)
        self.export_button = QPushButton("匯出命名設定…")
        self.export_button.setToolTip(
            "匯出已儲存的命名範本、藝人別名及標題清理規則。"
            "不包含尚未儲存的修改、標題擷取選項或其他 GUI 偏好設定。")
        self.export_button.clicked.connect(self._export_naming_settings)
        actions.insertWidget(2, self.export_button)
        actions.removeWidget(self.save_button)
        actions.addWidget(self.save_button)
        self.undo_shortcut = QShortcut(QKeySequence("Ctrl+Z"), self)
        self.redo_shortcut = QShortcut(QKeySequence("Ctrl+Y"), self)
        self.undo_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.redo_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.undo_shortcut.activated.connect(self.undo_edit)
        self.redo_shortcut.activated.connect(self.redo_edit)
        QApplication.instance().focusChanged.connect(self._history_focus_changed)
        self.tabs.currentChanged.connect(self._end_history_merge)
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
        self.setup_hint = QLabel("首次使用時，可以使用預設設定，或從 JSON 檔案匯入。匯入不會改寫原始檔。")
        self.layout().insertWidget(1, self.setup_hint)
        row = QHBoxLayout()
        self.setup_buttons = []
        for label, action in (("使用預設設定", self._initialize_defaults),
                              ("從檔案匯入設定…", self._import)):
            button = QPushButton(label)
            button.clicked.connect(action)
            row.addWidget(button)
            self.setup_buttons.append(button)
        self.layout().insertLayout(2, row)
        self.refresh()
        self._reset_edit_history()

    @property
    def template_form_dirty(self):
        return bool(self._template_working) or super().template_form_dirty

    def _remember_template_form(self):
        if self._selected_id is None or self._selected_id.startswith("builtin."):
            return
        library = self.host.library
        if library is None:
            return
        existing = next((entry for entry in library.templates if entry.id == self._selected_id), None)
        working = next((entry for entry in self._template_working if entry.id == self._selected_id), None)
        if existing is None and working is None:
            return
        entry = TemplateWorkingCopy(self._selected_id, self.name_edit.text(), self.template_edit.text(),
                                    working.is_new if working is not None else existing is None)
        others = list(self._template_working)
        index = next((i for i, value in enumerate(others) if value.id == entry.id), len(others))
        if existing is not None and (entry.display_name, entry.template) == (existing.display_name, existing.template):
            others = [value for value in others if value.id != entry.id]
        elif index < len(others):
            others[index] = entry
        else:
            others.append(entry)
        if not self._template_working and others:
            self._template_working_token = self._form_token
            self._template_working_generation = self.host.session.state.draft_generation
        self._template_working = tuple(others)
        if not others:
            self._template_working_token = None
            self._template_working_generation = None

    def _template_list_entries(self):
        library = self.host.library
        edits = {entry.id: entry for entry in self._template_working}
        existing = library.available_templates
        ids = {entry.id for entry in existing}
        return tuple(edits.get(entry.id, entry) for entry in existing) + tuple(
            entry for entry in self._template_working if entry.id not in ids)

    def _template_list_label(self, entry):
        dirty = any(value.id == entry.id for value in self._template_working)
        observation = self.host.session.state.library
        if isinstance(observation, LoadedNamingLibrary):
            saved = next((value for value in observation.library.available_templates if value.id == entry.id), None)
            dirty = dirty or saved != entry
        if dirty:
            return f"[未保存] {entry.display_name or '未命名範本（未保存）'}"
        return super()._template_list_label(entry)

    def _reset_template_edits(self):
        self._template_working = ()
        self._template_working_token = None
        self._template_working_generation = None

    def _check_template_basis(self):
        if self._template_working and (
                self._template_working_token != self._current_form_token()
                or self._template_working_generation != self.host.session.state.draft_generation):
            raise NamingSessionError("reload_required")

    def _show_entry(self, template_id):
        entry = next((value for value in self._template_working if value.id == template_id), None)
        library = self.host.library
        definition = next((value for value in library.available_templates if value.id == template_id), None)
        if entry is None and definition is None:
            raise NamingSessionError("missing_template")
        self._selected_id = template_id
        self._selection_missing = False
        self._adding = entry is not None and entry.is_new
        self._form_base = (definition.display_name, definition.template) if definition else ("", "")
        self._form_token = self._current_form_token()
        value = entry if entry is not None else definition
        with QSignalBlocker(self.name_edit), QSignalBlocker(self.template_edit):
            self.name_edit.setText(value.display_name)
            self.template_edit.setText(value.template)

    def _close_form_checkpoint(self):
        return super()._close_form_checkpoint() + (self._template_working, self._template_working_token,
                                                   self._template_working_generation)

    def _feedback_source(self):
        return super()._feedback_source() + (self._template_working,)

    def _error(self, error):
        super()._error(error)
        if isinstance(error, NamingLibraryError) and (error.field or "").startswith("templates"):
            self.status_label.setText(f"{error.code}: {error}")

    def capture_edit_snapshot(self):
        self._remember_template_form()
        library = self.host.library
        if library is None:
            return None
        values = LibraryEditValues(library.templates, library.default_template_id,
                                   library.artist_aliases, library.title_cleanup_rules)
        return ManagerEditSnapshot(values, self._selected_id, self._adding,
                                   self._selection_missing, self.replacement_combo.currentData(),
                                   self.name_edit.text(), self.template_edit.text(),
                                   self.alias_editor.rules, self.cleanup_editor.rules,
                                   self._template_working)

    def _history_available(self):
        if not isValid(self) or not isValid(self.host):
            return False
        state = self.host.session.state
        return (isValid(self) and not self._close_accepted and not self.close_in_progress
                and not self._confirming and not self._applying and not self._history_suspended
                and self.host.terminal_owner_available and not self.host.importing
                and self.host.controller.busy_task is BusyTask.NONE
                and self.host.undelivered_result is None and not state.reconciliations
                and isinstance(state.library, LoadedNamingLibrary)
                and self._history_context == (id(self.host.active), id(state.library)))

    def _reset_edit_history(self):
        snapshot = self.capture_edit_snapshot()
        self._history = [snapshot] if snapshot is not None else []
        self._history_index = len(self._history) - 1
        self._history_merge_key = None
        self._history_context = (id(self.host.active), id(self.host.session.state.library))
        self._update_history_actions()

    def _sync_edit_history(self):
        if not hasattr(self, "undo_button") or self._history_suspended:
            return
        result = self.host.last_result
        state = self.host.session.state
        applied = (isinstance(state.library, LoadedNamingLibrary)
                   and self.host.active is state.library
                   and self.host.controller.catalog_configuration == state.library
                   and self.host.controller.naming_ready and not self.host.dirty
                   and not self.form_dirty and not state.reconciliations)
        if (applied and result is not None and result.outcome is Outcome.COMMITTED
                and self.host.last_result_current
                and result.observation == state.library
                and result.request.operation_id != self._history_commit):
            self._history_commit = result.request.operation_id
            self._reset_edit_history()
        elif not self._history and applied:
            self._reset_edit_history()
        self._update_history_actions()

    def _update_history_actions(self):
        if not hasattr(self, "undo_button"):
            return
        available = self._history_available()
        undo = available and self._history_index > 0
        redo = available and self._history_index < len(self._history) - 1
        self.undo_button.setEnabled(undo)
        self.redo_button.setEnabled(redo)
        # Native text undo owns the key even when its own history is empty.
        focus = QApplication.focusWidget()
        text_focus = isinstance(focus, QLineEdit) and self.isAncestorOf(focus)
        self.undo_shortcut.setEnabled(undo and not text_focus)
        self.redo_shortcut.setEnabled(redo and not text_focus)

    def _end_history_merge(self, *args):
        self._history_merge_key = None

    def _history_focus_changed(self, old, new):
        self._end_history_merge()
        self._update_history_actions()

    def _record_edit_snapshot(self, merge_key=None):
        if not self._history_available():
            return
        snapshot = self.capture_edit_snapshot()
        if self._history_index < 0:
            self._reset_edit_history()
            return
        if snapshot == self._history[self._history_index]:
            return
        del self._history[self._history_index + 1:]
        if merge_key is not None and merge_key == self._history_merge_key and self._history_index > 0:
            if snapshot == self._history[self._history_index - 1]:
                self._history.pop()
                self._history_index -= 1
                merge_key = None
            else:
                self._history[self._history_index] = snapshot
        else:
            self._history.append(snapshot)
            if len(self._history) > 50:
                self._history.pop(0)
            self._history_index = len(self._history) - 1
        self._history_merge_key = merge_key
        self._update_history_actions()

    @contextmanager
    def _history_action(self):
        if self._history and self._history_available():
            self._history[self._history_index] = self.capture_edit_snapshot()
        self._history_merge_key = None
        self._history_suspended += 1
        try:
            yield
        finally:
            self._history_suspended -= 1
            if isValid(self) and isValid(self.host):
                self.refresh()

    def restore_edit_snapshot(self, snapshot):
        if not self._history_available():
            raise NamingSessionError("busy")
        if not isinstance(snapshot, ManagerEditSnapshot):
            raise TypeError("Expected ManagerEditSnapshot")
        # Check selection and built-in fields before changing any memory draft.
        library = replace(self.host.library, templates=snapshot.library.templates,
                          default_template_id=snapshot.library.default_template_id,
                          artist_aliases=snapshot.library.artist_aliases,
                          title_cleanup_rules=snapshot.library.title_cleanup_rules)
        working_ids = {entry.id for entry in snapshot.working_templates}
        if len(working_ids) != len(snapshot.working_templates):
            raise NamingSessionError("duplicate_template_id")
        if not snapshot.adding and snapshot.selected_id is not None:
            definition = library.resolve_template(snapshot.selected_id)
            if definition.id.startswith("builtin.") and (
                    snapshot.name != definition.display_name or snapshot.template != definition.template):
                raise NamingSessionError("protected_template")
        host, generation, state = self.host, self._form_generation, self.host.session.state
        with self._history_action():
            host.restore_library_edits(snapshot.library)
            after = host.session.state
            if (not isValid(self) or self.host is not host or not host.terminal_owner_available
                    or generation != self._form_generation or after.library is not state.library
                    or after.draft_generation != state.draft_generation + 1
                    or host.library != library):
                raise NamingSessionError("form_changed")
            self._template_working = snapshot.working_templates
            self._template_working_token = self._current_form_token() if self._template_working else None
            self._template_working_generation = after.draft_generation if self._template_working else None
            self._selected_id = snapshot.selected_id
            self._adding = snapshot.adding
            self._selection_missing = snapshot.selection_missing
            definition = (library.resolve_template(snapshot.selected_id)
                          if snapshot.selected_id is not None and not snapshot.adding else None)
            self._form_base = (definition.display_name, definition.template) if definition else ("", "")
            self._form_token = self._current_form_token()
            self._sync_rules()
            with QSignalBlocker(self.name_edit), QSignalBlocker(self.template_edit):
                self.name_edit.setText(snapshot.name)
                self.template_edit.setText(snapshot.template)
            self.alias_editor.set_rules(snapshot.aliases)
            self.cleanup_editor.set_rules(snapshot.cleanup)
            self._form_generation += 1
            self._validation_feedback = None
        with QSignalBlocker(self.replacement_combo):
            index = self.replacement_combo.findData(snapshot.replacement_id)
            self.replacement_combo.setCurrentIndex(max(index, 0))

    def _step_edit_history(self, step):
        self._history_merge_key = None
        target = self._history_index + step
        if not self._history_available() or not 0 <= target < len(self._history):
            return
        snapshot = self._history[target]
        try:
            self.restore_edit_snapshot(snapshot)
        except (NamingSessionError, ValueError, RuntimeError) as error:
            self._error(error)
        else:
            self._history_index = target
        self._update_history_actions()

    def undo_edit(self):
        self._step_edit_history(-1)

    def redo_edit(self):
        self._step_edit_history(1)

    def _add_working_template(self, name, template):
        self._require_editable()
        self._remember_template_form()
        template_id = "custom." + uuid4().hex
        if not self._template_working:
            self._template_working_token = self._current_form_token()
            self._template_working_generation = self.host.session.state.draft_generation
        self._template_working += (TemplateWorkingCopy(template_id, name, template, True),)
        self._form_generation += 1
        self._validation_feedback = None
        self._show_entry(template_id)

    def begin_add(self):
        with self._history_action():
            self._run(lambda: self._add_working_template("", ""))
        self._record_edit_snapshot()
        if self._adding:
            self.name_edit.setFocus()

    def copy_selected(self):
        def copy():
            self._require_editable()
            self._remember_template_form()
            if self._selected_id is None:
                raise NamingSessionError("missing_template")
            names = {normalize("NFC", value.display_name).casefold() for value in self._template_list_entries()}
            base = self.name_edit.text() or "未命名範本"
            name, count = base + "（複本）", 2
            while normalize("NFC", name).casefold() in names:
                name = f"{base}（複本 {count}）"
                count += 1
            self._add_working_template(name, self.template_edit.text())
        with self._history_action():
            self._run(copy)
        self._record_edit_snapshot()
        if self._adding:
            self.name_edit.setFocus()

    def delete_selected(self):
        def delete():
            self._require_editable()
            self._remember_template_form()
            selected = self._selected_id
            if selected is None or selected.startswith("builtin."):
                raise NamingSessionError("protected_template")
            ids = [value.id for value in self._template_list_entries()]
            index = ids.index(selected)
            library = self.host.library
            if any(entry.id == selected for entry in library.templates):
                self._check_template_basis()
                replacement = (self.replacement_combo.currentData()
                               if selected == library.default_template_id else None)
                # Core checks the replacement before publishing a memory-only draft.
                self.host.delete(selected, replacement_default_id=replacement)
                if self._template_working:
                    self._template_working_generation = self.host.session.state.draft_generation
            self._template_working = tuple(entry for entry in self._template_working if entry.id != selected)
            if not self._template_working:
                self._template_working_token = None
                self._template_working_generation = None
            ids.remove(selected)
            self._show_entry(ids[min(index, len(ids) - 1)])
            self._form_generation += 1
            self._validation_feedback = None
        with self._history_action():
            self._run(delete)
        self._record_edit_snapshot()

    def _selection_changed(self, current, previous):
        if self._close_accepted or self._refreshing or current is None:
            return
        if not self._editable():
            self.refresh()
            return
        with self._history_action():
            self._remember_template_form()
            self._show_entry(current.data(Qt.ItemDataRole.UserRole))
            self._form_generation += 1
        if self._history and self._history_available():
            self._history[self._history_index] = self.capture_edit_snapshot()
        self._update_history_actions()

    def _apply_forms(self, *, save=False):
        self._require_editable()
        self._remember_template_form()
        state, generation, host = self.host.session.state, self._form_generation, self.host
        self._check_template_basis()
        library = host.library
        if self._selected_id is not None and self._selected_id.startswith("builtin."):
            definition = library.resolve_template(self._selected_id)
            if (self.name_edit.text(), self.template_edit.text()) != (definition.display_name, definition.template):
                raise NamingLibraryError("protected_template", "內建範本不可修改。", field="templates")
        if (self.rules_dirty and (self._rules_token != self._current_form_token()
                or (library.artist_aliases, library.title_cleanup_rules) != self._rules_base)):
            raise NamingSessionError("reload_required")
        self._applying = True
        try:
            host.update_template_forms(self._template_working, artist_aliases=self.alias_editor.rules,
                                       title_cleanup_rules=self.cleanup_editor.rules)
            after = host.session.state
            if (not isValid(self) or self.host is not host or not host.terminal_owner_available
                    or generation != self._form_generation
                    or after.draft_generation != state.draft_generation + 1
                    or after.library is not state.library):
                raise NamingSessionError("form_changed")
            self._reset_template_edits()
            self._sync_rules()
            if self._selected_id is not None:
                self._show_entry(self._selected_id)
            if save:
                host.save()
            return True
        finally:
            self._applying = False
            if isValid(self) and not self._history_suspended:
                self.refresh()

    def save(self):
        self._history_merge_key = None
        with self._history_action():
            super().save()
        # Validation may have folded an ADD into the draft before a failed SAVE.
        # Keep the current entry normalized, preserving older undo steps and IDs.
        if self._history and self.host.library is not None:
            self._history[self._history_index] = self.capture_edit_snapshot()
        self._sync_edit_history()

    def reload(self):
        self._history_merge_key = None
        super().reload()

    def use_loaded_library(self):
        with self._history_action():
            super().use_loaded_library()
        state = self.host.session.state
        if (self.host.active is state.library and not self.host.dirty and not self.form_dirty
                and self.host.controller.catalog_configuration == state.library
                and self.host.controller.naming_ready and not state.reconciliations):
            self._reset_edit_history()

    def refresh(self):
        if self._history_suspended:
            return
        super().refresh()
        self._sync_edit_history()
        if not hasattr(self, "setup_buttons"):
            return
        state = self.host.session.state
        missing = isinstance(state.library, MissingNamingLibrary)
        self.setup_hint.setVisible(missing)
        for button in self.setup_buttons:
            button.setVisible(missing)
            button.setEnabled(missing and self.host.terminal_owner_available and not self.host.importing
                              and not self.close_in_progress and not self.host.dirty and not state.reconciliations)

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
        self.export_button.setEnabled(not self._exporting and self._export_snapshot() is not None)
        self._update_history_actions()

    def _export_snapshot(self):
        if (not isValid(self) or not self.host.terminal_owner_available
                or self._close_accepted or self.close_in_progress or self.host.importing
                or self.host.undelivered_result is not None or self.host.delivery_failure
                or self.host.controller.busy_task is not BusyTask.NONE):
            return None
        state = self.host.session.state
        saved = state.library
        if (state.reconciliations or not isinstance(saved, LoadedNamingLibrary)
                or self.host.active is not saved
                or self.host.controller.catalog_configuration != saved
                or self.host.controller.naming_readiness is not NamingReadiness.CATALOG_READY):
            return None
        return saved, state.draft_generation, self._form_generation, self._close_generation

    def _export_naming_settings(self):
        if self._exporting:
            return
        snapshot = self._export_snapshot()
        if snapshot is None:
            QMessageBox.warning(self, "無法匯出命名設定", "目前無法確認已儲存的命名設定，請先建立或重新讀取設定。")
            return

        self._exporting = True
        self._update_actions()
        dispatched = False
        try:
            if self.form_dirty or self.host.dirty:
                QMessageBox.information(self, "匯出已儲存的設定",
                                        "目前有尚未儲存的修改；匯出檔不會包含這些修改。")
            if self._export_snapshot() != snapshot:
                return
            filename, _ = QFileDialog.getSaveFileName(
                self, "匯出命名設定", "music-renamer-naming-settings.json", "JSON files (*.json)",
                options=QFileDialog.Option.DontConfirmOverwrite)
            if not filename or self._export_snapshot() != snapshot:
                return
            destination = Path(filename)
            if destination.name and not destination.suffix:
                destination = destination.with_suffix(".json")
            saved = snapshot[0]
            try:
                protected = (saved.token.path, default_catalog_path(),
                             default_settings_path(), default_naming_library_path())
            except (ApplicationSettingsError, NamingLibraryStoreError):
                QMessageBox.warning(self, "無法匯出命名設定", "無法確認本機設定路徑，請確認應用程式的設定資料夾可用。")
                return
            settings_path = getattr(getattr(self.parent(), "extraction_settings", None), "path", None)
            if isinstance(settings_path, Path):
                protected += (settings_path,)
            self._export_request = object()
            worker = NamingExportWorker(saved.library, destination, protected, self._export_request)
            worker.signals.finished.connect(self._export_finished, Qt.ConnectionType.QueuedConnection)
            try:
                QThreadPool.globalInstance().start(worker)
            except RuntimeError:
                QMessageBox.warning(self, "無法匯出命名設定", "無法啟動背景匯出，請稍後再試。")
                return
            dispatched = True
        finally:
            if not dispatched:
                self._export_request = None
                self._exporting = False
                self._recover_actions_after_guard()

    @Slot(object, str)
    def _export_finished(self, request, error):
        if request is None or self._export_request is not request or self._export_result is not None:
            return
        self._export_result = error
        self._deliver_export_result()

    def _recover_actions_after_guard(self):
        super()._recover_actions_after_guard()
        if isValid(self) and self._export_result is not None:
            # Let done()/closeEvent() finish deciding whether the Manager stays open.
            QTimer.singleShot(0, self, self._deliver_export_result)

    @Slot()
    def _deliver_export_result(self):
        if self._export_result is None or not isValid(self):
            return
        closed = self._close_accepted or not isValid(self.host) or self.host._closing
        if not closed and self.close_in_progress:
            return

        error, self._export_result = self._export_result, None
        self._export_request = None
        try:
            if closed:
                return
            if error:
                QMessageBox.warning(self, "無法匯出命名設定", error)
            else:
                QMessageBox.information(self, "匯出命名設定", "已匯出已儲存的命名設定。")
        finally:
            self._exporting = False
            self._recover_actions_after_guard()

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
            if result.failure.code == "already_exists" and result.request.operation is Operation.INITIALIZE:
                message = "已有命名設定，無法覆寫。請重新讀取目前的設定。"
            elif result.failure.code == "invalid_document" and result.request.operation is Operation.LOAD:
                message = "目前的設定檔案損壞或內容無效。請檢查檔案後重新讀取。"
            elif result.request.operation is Operation.SAVE and result.outcome is Outcome.NOT_COMMITTED:
                message = "保存失敗，修改仍保留。"
            else:
                message = "無法完成命名設定操作，請檢查詳細資訊。"
        elif self.host.importing:
            message = ("已請求取消匯入，等待背景操作的最終結果。" if self._import_cancelled else
                       "正在唯讀驗證匯入來源；尚未建立命名設定。")
        elif self._import_error:
            message, details = self._import_error
            self.status_label.setToolTip(details)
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
            if result.request is self._import_request:
                message = "已成功匯入命名設定。"
            else:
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
        self._remember_template_form()
        super()._form_edited(*args)
        self._render_status()
        self._update_actions()
        entries = {entry.id: entry for entry in self._template_list_entries()} if self.host.library else {}
        for row in range(self.list.count()):
            item = self.list.item(row)
            entry = entries.get(item.data(Qt.ItemDataRole.UserRole))
            if entry is not None:
                item.setText(self._template_list_label(entry))
        sender = self.sender()
        if sender in (self.name_edit, self.template_edit):
            key = sender
        elif sender in (self.alias_editor, self.cleanup_editor) and sender.edit_key is not None:
            key = (sender, sender.edit_key)
        else:
            key = None
        if not self._history_suspended:
            self._record_edit_snapshot(key)

    def _editable(self):
        return super()._editable() and not self.host.importing

    def _initialize_defaults(self):
        if (self.close_in_progress or self.host.importing or self.host.dirty
                or not self.host.terminal_owner_available):
            return
        self._import_error = None
        self._run(lambda: self.host.initialize(NamingLibrary()))

    def _import(self):
        host = self.host
        if (self.close_in_progress or host.importing or host.dirty or not host.terminal_owner_available
                or host.session.state.reconciliations
                or not isinstance(host.session.state.library, MissingNamingLibrary)):
            return
        target = host.session.state
        # Keep ownership across modal picker/confirmation event loops.
        host.importing = True
        self._import_error = None
        self.refresh()
        try:
            path, _ = QFileDialog.getOpenFileName(self, "選擇命名設定檔", "", "JSON (*.json)")
            host.importing = False
            if not self._import_view_available():
                return
            if not path or target is not host.session.state:
                self.refresh()
                return
            self.begin_import(Path(path))
        except Exception as error:
            # Session retains pending for ambiguous submission. A thrown submit
            # is not evidence of definite rejection or completion.
            reader = self.host.import_reader
            pending = reader is not None and reader.session.state.pending is not None
            self.host.importing = pending
            if pending:
                self._import_cancelled = True
            if isValid(self):
                self._set_import_error(getattr(error, "code", None), str(error))
                self.refresh()

    def _set_import_error(self, code, details=""):
        messages = {
            "invalid_document": "設定檔案損壞或內容無效，無法匯入。",
            "unsupported_import_format": "不支援此設定格式或版本，無法匯入。",
            "ambiguous_import_format": "設定檔混合了不同格式，無法安全匯入。",
            "import_missing": "找不到所選的設定檔。",
            "invalid_import_path": "請選擇其他命名設定檔案。",
            "select_default_required": "請先選擇匯入後要使用的預設範本。",
        }
        self._import_error = (messages.get(code, "無法讀取或匯入設定檔，請檢查來源後再試。"),
                              "\n".join(filter(None, (code, details))))

    def _import_view_available(self):
        if not isValid(self) or not isValid(self.host) or self.close_in_progress or self._close_accepted:
            return False
        owner = self.parent()
        return (owner is not None and isValid(owner) and owner.manager_dialog is self
                and not owner._exit_accepted and not self.host._closing)

    def begin_import(self, path, *, runner=None):
        """Explicit read-only source load; initialization requires a second confirmation."""
        host = self.host
        if (self.close_in_progress or host._closing or host.dirty or host.importing
                or not host.terminal_owner_available
                or host.session.state.reconciliations
                or not isinstance(host.session.state.library, MissingNamingLibrary)):
            raise NamingSessionError("missing_observation_required")
        if not path.is_absolute() or path == host.session.state.library_path:
            raise NamingSessionError("invalid_import_path")
        host.importing = True
        self._import_cancelled = False
        self._import_error = None
        reader = TemplateManagerHost(library_path=path, runner=runner or ThreadPoolStoreRunner(
                library_factory=NamingImportReader))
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
            if (not self._import_view_available() or host.import_reader is not reader
                    or not host.importing or not reader.owns_terminal_notice(notice)):
                return
            if self._import_cancelled:
                self._import_error = ("匯入已取消；未建立命名設定。", "")
                return
            result = notice.result
            if result.failure:
                self._set_import_error(result.failure.code,
                                       "\n".join(detail.message for detail in result.failure.details))
                return
            observation = result.observation
            if not isinstance(observation, LoadedNamingLibrary):
                self._set_import_error("import_missing")
                return
            library = observation.library
            definitions = library.available_templates
            labels = [f"{entry.display_name} ({entry.id})" for entry in definitions]
            target = host.session.state
            selected, ok = QInputDialog.getItem(self, "選擇預設範本", "請選擇匯入後要使用的預設範本：",
                                               ["請選擇預設範本", *labels], 0, False)
            if not ok or not self._import_is_current(reader, observation, target):
                return
            if selected not in labels:
                self._set_import_error("select_default_required")
                return
            message = "確定匯入命名設定，並使用所選的預設範本？"
            if isinstance(observation, NamingImportObservation) and observation.ignores_extraction:
                message += "\n來源檔含有標題擷取選項；這些選項不會套用，將保留目前的標題擷取設定。"
            if QMessageBox.question(self, "確認匯入", message,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            if not self._import_is_current(reader, observation, target):
                return
            candidate = replace(library, revision=0, default_template_id=definitions[labels.index(selected)].id)
            host.importing = False
            self._import_request = host.initialize(candidate)
        except Exception as error:
            if self._import_view_available():
                self._set_import_error(getattr(error, "code", None), str(error))
        finally:
            if isValid(host) and host.import_reader is reader:
                host.importing = False
                if self._import_view_available():
                    self.refresh()
                if not host._closing:
                    host.changed.emit()

    def _import_is_current(self, reader, observation, target):
        return (self._import_view_available() and self.host.import_reader is reader
                and self.host.importing and not self._import_cancelled
                and isValid(reader) and reader.session.state.library is observation
                and self.host.session.state is target and isinstance(target.library, MissingNamingLibrary)
                and self.host.terminal_owner_available
                and self.host.controller.busy_task is BusyTask.NONE)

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

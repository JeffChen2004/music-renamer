"""Standalone template drafts; no application activation or Binding persistence."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4
from weakref import ref

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout,
)

from music_renamer_core.naming_library import (
    MUSIC_RENAMER_TEMPLATE_ID, NamingLibraryError, TemplateDefinition,
)
from music_renamer_core.naming_library_store import LoadedNamingLibrary, MissingNamingLibrary
from .naming_binding import NamingBinding, NamingMode
from .naming_session import NamingSession, NamingSessionError, Operation, Outcome, Resource, Unavailable
from .naming_store_runner import ThreadPoolStoreRunner


class _ObservedRunner:
    """Deliver through the Session first; notify views only for owned results."""

    def __init__(self, host):
        self._host = ref(host)

    def submit(self, request, cancellation, callback):
        host = self._host()
        if host is None:
            raise NamingSessionError("owner_unavailable")
        def delivered(result):
            host.receive(result, callback)
        host.runner.submit(request, cancellation, delivered)


class TemplateManagerHost(QObject):
    """A caller-owned, long-lived owner; never parent this to a short-lived Dialog.

    Explicit paths only. The synthetic Binding draft sets the resource cursor,
    not a persisted selection or application mode. No construction-time IO.
    None protection context disables all deletion; () explicitly means no
    known app-local selection. Callers must keep the event loop/host alive.
    """

    changed = Signal()

    def __init__(self, *, library_path: str | Path, binding_path: str | Path,
                 protected_template_ids: tuple[str, ...] | None = None, runner=None):
        super().__init__()
        if protected_template_ids is not None:
            if not isinstance(protected_template_ids, tuple):
                raise TypeError("Expected immutable selection protection context")
            for template_id in protected_template_ids:
                NamingBinding(NamingMode.SHARED, str(library_path), template_id)
        self.protected_template_ids = protected_template_ids
        self.runner = runner if runner is not None else ThreadPoolStoreRunner()
        self.session = NamingSession(_ObservedRunner(self), binding_path=binding_path)
        self.session.set_binding_draft(NamingBinding(
            NamingMode.SHARED, str(library_path), MUSIC_RENAMER_TEMPLATE_ID))
        self.last_result = None
        self.last_result_current = False
        self.delivery_failure = None
        self.undelivered_result = None

    def receive(self, result, callback):
        state = self.session.state
        current = (result.request.binding_generation == state.binding_generation
                   and result.request.draft_generation == state.draft_generation
                   and result.request.path == state.library_path)
        try:
            accepted = callback(result)
        except Exception as error:
            self.delivery_failure = f"{type(error).__name__}: {error}"
            self.undelivered_result = result
            self.changed.emit()
            return
        if accepted:
            self.last_result = result
            self.last_result_current = current
            self.delivery_failure = None
            self.undelivered_result = None
            self.changed.emit()

    def recover_delivery(self):
        """Explicit re-delivery only; never dispatch a second Store write."""
        if self.undelivered_result is None:
            raise NamingSessionError("no_delivery_failure")
        self.receive(self.undelivered_result, self.session.accept_result)

    @property
    def library(self):
        state = self.session.state
        if state.library_draft is not None:
            return state.library_draft.library
        return state.library.library if isinstance(state.library, LoadedNamingLibrary) else None

    @property
    def dirty(self):
        state = self.session.state
        return state.library_draft is not None and (
            not isinstance(state.library, LoadedNamingLibrary)
            or state.library_draft.library != state.library.library)

    def _idle(self):
        if self.session.state.pending is not None:
            raise NamingSessionError("busy")

    def _draft(self):
        self._idle()
        if not isinstance(self.session.state.library, LoadedNamingLibrary) or self.library is None:
            raise NamingSessionError("loaded_library_required")
        return self.library

    def _apply(self, library):
        self.session.set_library_draft(library)
        self.changed.emit()

    def add(self, name, template, *, template_id=None):
        library = self._draft()
        definition = TemplateDefinition(template_id if template_id is not None else
                                        "custom." + uuid4().hex, name, template)
        self._apply(library.add_template(definition))
        return definition.id

    def copy(self, template_id, name, *, new_id=None):
        library = self._draft()
        target = new_id if new_id is not None else "custom." + uuid4().hex
        self._apply(library.copy_template(template_id, new_id=target, display_name=name))
        return target

    def edit(self, template_id, name, template):
        self._apply(self._draft().edit_template(template_id, display_name=name, template=template))

    def delete(self, template_id, *, replacement_default_id=None):
        library = self._draft()
        if self.protected_template_ids is None:
            raise NamingSessionError("selection_context_required")
        if template_id in self.protected_template_ids:
            raise NamingSessionError("selected_template_protected")
        self._apply(library.delete_template(template_id, replacement_default_id=replacement_default_id))

    def reload(self):
        self._idle()
        requirements = self.session.state.reconciliations
        request = (self.session.reconcile(requirements[0].result.request.operation_id)
                   if requirements else self.session.load_library())
        return self._after_dispatch(request)

    def save(self):
        self._draft()
        if self.session.state.library_draft is None:
            raise NamingSessionError("loaded_draft_required")
        request = self.session.save_library()
        return self._after_dispatch(request)

    def _after_dispatch(self, request):
        # Session may record a confirmed submission rejection synchronously,
        # without a Runner callback. Present that owned terminal record too.
        state = self.session.state
        if state.pending is None and state.outcomes and state.outcomes[-1].request == request:
            self.last_result = state.outcomes[-1]
            self.last_result_current = (
                request.binding_generation == state.binding_generation
                and request.draft_generation == state.draft_generation)
        self.changed.emit()
        return request

    def use_loaded_library(self):
        """Explicit discard/rebase, only after observing any unresolved outcome."""
        self._idle()
        observation = self.session.state.library
        if not isinstance(observation, LoadedNamingLibrary):
            raise NamingSessionError("loaded_library_required")
        for requirement in self.session.state.reconciliations:
            if requirement.observed != observation:
                raise NamingSessionError("reload_required")
        for requirement in self.session.state.reconciliations:
            self.session.acknowledge_reconciliation(requirement.result.request.operation_id)
        self.session.discard_draft(Resource.LIBRARY)
        self.session.set_library_draft(observation.library)
        self.changed.emit()

    def discard_local_changes(self):
        self._idle()
        self.session.discard_draft(Resource.LIBRARY)
        self.changed.emit()


_MESSAGES = {
    "protected_template": "內建範本不可修改或刪除；請先複製。",
    "selection_context_required": "未提供可靠的選取資訊，因此禁止刪除。",
    "selected_template_protected": "此範本是本應用程式已保存的選取項目，不能刪除。",
    "default_replacement_required": "刪除預設範本前，請明確選擇替代預設。",
    "missing_template": "範本或替代預設不存在。",
    "invalid_template": "檔名格式語法無效。",
    "busy": "背景操作進行中，不能重複提交。",
    "stale_save": "設定已由其他來源修改；草稿保留，請重新讀取。",
    "lock_timeout": "等待設定鎖逾時；未確認提交，草稿保留。",
    "cancelled_before_commit": "已在提交前取消；草稿保留。",
    "commit_outcome_unknown": "提交結果未知；禁止再次保存，請讀取並核對結果。",
    "reconciliation_required": "請先讀取並處理未解決的提交結果。",
    "reload_required": "尚未取得可核對的讀取結果。",
    "loaded_library_required": "需要有效的既有 Library；不會自動初始化。",
    "unexpected_error": "背景操作發生未預期錯誤；請檢查提交狀態。",
}


class TemplateManagerDialog(QDialog):
    """Standalone view; Save never activates a template or closes the Dialog."""

    def __init__(self, host: TemplateManagerHost, parent=None, *, ask=None):
        super().__init__(parent)
        self.host = host
        self._ask = ask
        self._selected_id = None
        self._form_base = ("", "")
        self._form_token = None
        self._seen_load_result = None
        self._selection_missing = False
        self._adding = False
        self._refreshing = False
        self._close_accepted = False
        self.setWindowTitle("管理檔名範本")
        self.resize(760, 480)
        self.list = QListWidget()
        self.name_edit = QLineEdit()
        self.template_edit = QLineEdit()
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.draft_label = QLabel()
        self.replacement_combo = QComboBox()
        form = QFormLayout()
        form.addRow("名稱：", self.name_edit)
        form.addRow("檔名格式：", self.template_edit)
        form.addRow("刪除預設時的替代項目：", self.replacement_combo)
        root = QVBoxLayout(self)
        root.addWidget(QLabel("管理 Library 草稿；保存不會套用至目前命名設定。"))
        root.addWidget(self.list)
        root.addLayout(form)
        root.addWidget(self.draft_label)
        actions = QHBoxLayout()
        for attribute, label, action in (
            ("add_button", "新增", self.begin_add),
            ("copy_button", "複製", self.copy_selected),
            ("apply_button", "套用表單至草稿", self.apply_form),
            ("delete_button", "刪除", self.delete_selected),
            ("save_button", "保存 Library", self.save),
            ("reload_button", "重新讀取", self.reload),
            ("reset_button", "採用讀取結果", self.use_loaded_library),
            ("delivery_button", "重新交付結果", self._recover_delivery),
            ("cancel_button", "取消 / 關閉", self.reject),
        ):
            button = QPushButton(label)
            setattr(self, attribute, button)
            button.clicked.connect(action)
            actions.addWidget(button)
        root.addWidget(self.status_label)
        root.addLayout(actions)
        self.list.currentItemChanged.connect(self._selection_changed)
        self.name_edit.textChanged.connect(self._update_actions)
        self.template_edit.textChanged.connect(self._update_actions)
        host.changed.connect(self.refresh)
        self.refresh()

    @property
    def form_dirty(self):
        return (self.name_edit.text(), self.template_edit.text()) != self._form_base

    def _confirm(self, reason):
        return self._question(reason) if self._ask is None else self._ask(reason)

    @Slot()
    def _recover_delivery(self):
        self._run(self.host.recover_delivery)

    def _question(self, reason):
        messages = {
            "form": "表單尚未套用。放棄表單修改並繼續？（否：留在目前表單）",
            "reload": "重新讀取會保留未保存草稿，不會自動合併或捨棄。繼續？",
            "discard": "放棄本地表單與 Library 草稿修改？已提交的資料不會撤銷。",
            "unknown": "仍有未解決的提交結果；關閉後 host 會保留記錄。確定關閉？",
        }
        return QMessageBox.question(self, "確認", messages[reason],
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _error(self, error):
        code = getattr(error, "code", "unexpected_error")
        self.status_label.setText(f"{code}: {_MESSAGES.get(code, str(error))}")
        issues = getattr(error, "issues", ())
        self.status_label.setToolTip(str(error) + "\n" + "\n".join(str(x) for x in issues))

    def _run(self, action):
        try:
            return action()
        except (NamingLibraryError, NamingSessionError, RuntimeError, ValueError, TypeError) as error:
            self._error(error)
            self._update_actions()
            return None

    def _discard_form(self):
        return not self.form_dirty or self._confirm("form")

    def _current_form_token(self):
        state = self.host.session.state
        if state.library_draft is not None:
            return state.library_draft.base_token
        return state.library.token if isinstance(state.library, LoadedNamingLibrary) else None

    def _show_entry(self, template_id):
        self._selected_id = template_id
        self._selection_missing = False
        self._adding = False
        definition = self.host.library.resolve_template(template_id)
        self._form_base = (definition.display_name, definition.template)
        self._form_token = self._current_form_token()
        with QSignalBlocker(self.name_edit), QSignalBlocker(self.template_edit):
            self.name_edit.setText(definition.display_name)
            self.template_edit.setText(definition.template)

    def _selection_changed(self, current, previous):
        if self._refreshing or current is None:
            return
        if not self._discard_form():
            with QSignalBlocker(self.list):
                self.list.setCurrentItem(previous)
            return
        self._show_entry(current.data(Qt.ItemDataRole.UserRole))
        self.refresh()

    def refresh(self):
        library = self.host.library
        state = self.host.session.state
        result = self.host.last_result
        if (result is not None and result.request.operation is Operation.LOAD
                and result is not self._seen_load_result):
            self._seen_load_result = result
            if (self.host.last_result_current and isinstance(result.observation, LoadedNamingLibrary)
                    and result.observation == state.library and not self.host.dirty
                    and not self.form_dirty and not self._adding and self._selected_id is not None):
                if any(entry.id == self._selected_id for entry in library.available_templates):
                    self._show_entry(self._selected_id)
                else:
                    self._selected_id = None
                    self._selection_missing = True
                    self._form_base = ("", "")
                    self._form_token = None
                    with QSignalBlocker(self.name_edit), QSignalBlocker(self.template_edit):
                        self.name_edit.clear()
                        self.template_edit.clear()
        self._refreshing = True
        replacement = self.replacement_combo.currentData()
        with QSignalBlocker(self.list), QSignalBlocker(self.replacement_combo):
            self.list.clear()
            self.replacement_combo.clear()
            self.replacement_combo.addItem("請明確選擇", None)
            if library is not None:
                for entry in library.available_templates:
                    kind = "內建" if entry.id.startswith("builtin.") else "自訂"
                    item = QListWidgetItem(f"[{kind}] {entry.display_name}")
                    item.setData(Qt.ItemDataRole.UserRole, entry.id)
                    self.list.addItem(item)
                    if entry.id == self._selected_id:
                        self.list.setCurrentItem(item)
                    else:
                        self.replacement_combo.addItem(entry.display_name, entry.id)
                if self._selected_id is None and not self._adding and not self._selection_missing:
                    self._show_entry(library.available_templates[0].id)
                    self.list.setCurrentRow(0)
                index = self.replacement_combo.findData(replacement)
                self.replacement_combo.setCurrentIndex(max(index, 0))
        self._refreshing = False
        state = self.host.session.state
        result = self.host.last_result
        if self.host.delivery_failure is not None:
            self.status_label.setText("delivery_failure: 結果交付失敗；不能重新提交保存。")
            self.status_label.setToolTip(self.host.delivery_failure)
        elif state.pending is not None:
            self.status_label.setText("背景操作中；取消請求不代表已停止或未提交。")
        elif result is not None and result.failure is not None:
            self._error(result.failure)
        elif state.reconciliations:
            self.status_label.setText("提交結果需要核對；請重新讀取，再明確採用結果或保留草稿。")
        elif isinstance(state.library, MissingNamingLibrary):
            self.status_label.setText("Library 不存在；本階段不提供初始化。")
        elif isinstance(state.library, Unavailable):
            self._error(state.library.failure)
        elif self.host.dirty:
            self.status_label.setText("有未保存的 Library 草稿。")
        elif self._selection_missing:
            self.status_label.setText("missing_template: 原選取範本已不存在，請明確選取其他項目。")
        elif result is not None and result.outcome is Outcome.COMMITTED:
            self.status_label.setText("已確認保存；未套用至 Controller。" if self.host.last_result_current
                                      else "舊操作已提交；目前草稿未標為已保存。")
        else:
            self.status_label.setText("尚未讀取 Library。" if state.library is None else
                                      "Library 已讀取；表單修改不會自動保存。")
        self._update_actions()

    def _update_actions(self):
        state = self.host.session.state
        idle = state.pending is None
        loaded = isinstance(state.library, LoadedNamingLibrary) and self.host.library is not None
        editable = idle and loaded
        revision = state.library.token.revision if isinstance(state.library, LoadedNamingLibrary) else "—"
        self.draft_label.setText(
            f"已讀取 revision：{revision} · 表單：{'未套用' if self.form_dirty else '無修改'} · "
            f"Library 草稿：{'未保存' if self.host.dirty else '無修改'}")
        builtin = self._selected_id is not None and self._selected_id.startswith("builtin.")
        form_editable = editable and (self._adding or self._selected_id is not None)
        self.list.setEnabled(editable)
        self.name_edit.setReadOnly(not form_editable or builtin and not self._adding)
        self.template_edit.setReadOnly(not form_editable or builtin and not self._adding)
        self.add_button.setEnabled(editable)
        self.copy_button.setEnabled(editable and self._selected_id is not None)
        self.apply_button.setEnabled(form_editable and (self._adding or not builtin) and self.form_dirty)
        protected = self.host.protected_template_ids
        self.delete_button.setEnabled(editable and self._selected_id is not None and not builtin
                                      and protected is not None and self._selected_id not in protected)
        self.delete_button.setToolTip("未提供可靠 selection context，禁止刪除。" if protected is None else
                                     "已保存的選取範本不能刪除。" if self._selected_id in protected else "")
        self.save_button.setEnabled(editable and self.host.dirty and not state.reconciliations)
        self.reload_button.setEnabled(idle)
        self.reset_button.setEnabled(editable and all(x.observed == state.library for x in state.reconciliations))
        self.replacement_combo.setEnabled(editable)
        self.delivery_button.setEnabled(self.host.undelivered_result is not None)

    def begin_add(self):
        if self.host.session.state.pending is not None:
            self._error(NamingSessionError("busy"))
            return
        if not self._discard_form():
            return
        self._selected_id = None
        self._selection_missing = False
        self._adding = True
        self._form_base = ("", "")
        self._form_token = self._current_form_token()
        self.name_edit.clear()
        self.template_edit.clear()
        self.refresh()
        self.name_edit.setFocus()

    def apply_form(self):
        name, template = self.name_edit.text(), self.template_edit.text()
        def apply():
            if not self._adding and self._selected_id is None:
                raise NamingSessionError("missing_template")
            if (self.host.session.state.library_draft is None
                    and self._form_token != self._current_form_token()):
                raise NamingSessionError("reload_required")
            if self._adding:
                selected = self.host.add(name, template)
            else:
                self.host.edit(self._selected_id, name, template)
                selected = self._selected_id
            self._show_entry(selected)
            self.refresh()
            return True
        return self._run(apply)

    def copy_selected(self):
        if not self._discard_form():
            return
        def copy():
            entry = self.host.library.resolve_template(self._selected_id)
            selected = self.host.copy(entry.id, entry.display_name + "（複本）")
            self._show_entry(selected)
            self.refresh()
        self._run(copy)

    def delete_selected(self):
        if not self._discard_form():
            return
        def delete():
            library = self.host.library
            replacement = (self.replacement_combo.currentData()
                           if self._selected_id == library.default_template_id else None)
            self.host.delete(self._selected_id, replacement_default_id=replacement)
            self._selected_id = None
            self._form_base = ("", "")
            self.refresh()
        self._run(delete)

    def save(self):
        if self.form_dirty and self.apply_form() is not True:
            return
        self._run(self.host.save)

    def reload(self):
        if (self.form_dirty or self.host.dirty) and not self._confirm("reload"):
            return
        self._run(self.host.reload)

    def use_loaded_library(self):
        if (self.form_dirty or self.host.dirty) and not self._confirm("discard"):
            return
        def reset():
            self.host.use_loaded_library()
            self._selected_id = None
            self._selection_missing = False
            self._adding = False
            self._form_base = ("", "")
            self.refresh()
        self._run(reset)

    def done(self, result):
        # All ordinary accept/reject/Escape/X routes share this nonblocking guard.
        self._close_accepted = False
        if not self.host.session.request_close():
            self.status_label.setText("已請求取消；仍須等待背景操作的最終結果後才能關閉。")
            return
        if self.host.session.state.reconciliations and not self._confirm("unknown"):
            return
        if (self.form_dirty or self.host.dirty) and not self._confirm("discard"):
            return
        self.host.discard_local_changes()
        self._selected_id = None
        self._selection_missing = False
        self._adding = False
        self._form_base = ("", "")
        self.name_edit.clear()
        self.template_edit.clear()
        self.refresh()
        super().done(result)
        self._close_accepted = True

    def closeEvent(self, event):
        self.reject()
        if self._close_accepted:
            event.accept()
        else:
            event.ignore()

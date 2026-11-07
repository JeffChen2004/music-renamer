"""Standalone template drafts; no application activation or Binding persistence."""

from __future__ import annotations

from pathlib import Path
from dataclasses import dataclass, replace
from enum import Enum
from threading import get_ident
from uuid import UUID, uuid4
from unicodedata import normalize
from weakref import ref
from shiboken6 import isValid

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from music_renamer_core.naming_library import (
    NamingLibraryError, TemplateDefinition,
)
from music_renamer_core.naming_library_store import LoadedNamingLibrary, MissingNamingLibrary
from music_renamer_core.normalization import ArtistAliasRule, TitleCleanupRule
from .naming_session import NamingSession, NamingSessionError, Operation, Outcome, Resource, StoreResult, Unavailable
from .naming_store_runner import ThreadPoolStoreRunner
from .naming_close import NamingClosePreflight
from .shared_rules_editor import SharedRulesEditor


@dataclass(frozen=True, slots=True)
class LibraryEditValues:
    """Editable, validated content only. Persistence identity stays in Session."""
    templates: tuple[TemplateDefinition, ...]
    default_template_id: str
    artist_aliases: tuple[ArtistAliasRule, ...]
    title_cleanup_rules: tuple[TitleCleanupRule, ...]


@dataclass(frozen=True, slots=True)
class TemplateWorkingCopy:
    id: str
    display_name: str
    template: str
    is_new: bool


@dataclass(frozen=True, slots=True)
class ManagerEditSnapshot:
    library: LibraryEditValues
    selected_id: str | None
    adding: bool
    selection_missing: bool
    replacement_id: str | None
    name: str
    template: str
    aliases: tuple[ArtistAliasRule, ...]
    cleanup: tuple[TitleCleanupRule, ...]
    working_templates: tuple[TemplateWorkingCopy, ...] = ()


@dataclass(frozen=True, slots=True)
class ManagerTerminalNotice:
    """Projection of one accepted Session outcome, never the Manager draft.

    A constructor is not proof of origin: callers must verify with the registered
    host's owns_terminal_notice(). Session history remains the record of truth.
    """

    owner_id: UUID
    result: StoreResult

    def __post_init__(self):
        if not isinstance(self.owner_id, UUID) or not isinstance(self.result, StoreResult):
            raise TypeError("Expected immutable Manager outcome identity")

    @property
    def operation_id(self):
        return self.result.request.operation_id

    @property
    def path(self):
        return self.result.request.path

    @property
    def operation(self):
        return self.result.request.operation

    @property
    def outcome(self):
        return self.result.outcome

    @property
    def confirmed_committed(self):
        return self.outcome is Outcome.COMMITTED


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


class TemplateFormOperation(Enum):
    UNCHANGED = "unchanged"
    ADD = "add"
    EDIT = "edit"


class TemplateManagerHost(QObject):
    """A caller-owned, long-lived owner; never parent this to a short-lived Dialog.

    Construction performs no IO. Keep the event loop and owner alive until
    pending requests reach a terminal result.
    """

    changed = Signal()
    terminal = Signal(object)

    def __init__(self, *, library_path: str | Path, runner=None):
        super().__init__()
        self._owner_thread = get_ident()
        self._owner_id = uuid4()
        self._closing = False
        self._close_reservation = None
        self.runner = runner if runner is not None else ThreadPoolStoreRunner()
        self.session = NamingSession(_ObservedRunner(self), library_path=library_path)
        self.last_result = None
        self.last_result_current = False
        self.delivery_failure = None
        self.undelivered_result = None

    def receive(self, result, callback):
        state = self.session.state
        current = (result.request.draft_generation == state.draft_generation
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
            # Session owns the result before any synchronous observer runs.
            self.terminal.emit(ManagerTerminalNotice(self.owner_id, result))
            self.changed.emit()

    @property
    def owner_id(self):
        return self._owner_id

    @property
    def terminal_owner_available(self):
        """Read-only registration availability, not a Store admission grant."""
        return (isValid(self) and get_ident() == self._owner_thread
                and self._close_reservation is None
                and not self._closing and self.session.state.pending is None)

    @property
    def terminal_notices(self):
        """Bounded Session history projection; unresolved outcomes outlive it."""
        return tuple(ManagerTerminalNotice(self.owner_id, result)
                     for result in self.session.state.outcomes)

    def owns_terminal_notice(self, notice):
        state = self.session.state
        return (isValid(self) and get_ident() == self._owner_thread
                and isinstance(notice, ManagerTerminalNotice) and notice.owner_id == self.owner_id
                and any(result is notice.result for result in state.outcomes)
                and notice.result.request.resource is Resource.LIBRARY
                and notice.path == state.library_path
                and notice.result.request.draft_generation == state.draft_generation)

    def close_preflight(self, *, dialog=None):
        """Pure check, including a live Dialog's unsaved form when supplied.

        A caller must pass the open Dialog; host-only checks cannot observe form
        edits. Closed Dialogs need not be retained just to report UNKNOWN.
        """
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        if dialog is not None and (not isValid(dialog) or dialog.host is not self):
            raise NamingSessionError("foreign_dialog")
        state = self.session.state
        return NamingClosePreflight(ref(self), (state, self._closing),
            pending=state.pending is not None, draft_dirty=self.dirty,
            unresolved=bool(state.reconciliations),
            form_dirty=(dialog.form_dirty or dialog.close_in_progress) if dialog is not None else False,
            dialog=ref(dialog) if dialog is not None else None,
            form_checkpoint=dialog._close_form_checkpoint() if dialog is not None else None)

    def _close_checkpoint_current(self, check):
        dialog = check.dialog() if check.dialog is not None else None
        return (check.owner() is self
                and (check.dialog is None or dialog is not None and isValid(dialog) and dialog.host is self)
                and check == self.close_preflight(dialog=dialog))

    def _seal_naming_close(self):
        self._closing = True

    def _close_checkpoint_current_without_callbacks(self, check):
        return self._close_checkpoint_current(check)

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
        if self._close_reservation is not None:
            raise NamingSessionError("busy")
        if self._closing:
            raise NamingSessionError("owner_unavailable")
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

    def restore_library_edits(self, values: LibraryEditValues):
        """Restore memory-only edits against the current draft's original base."""
        library = self._draft()
        if self.undelivered_result is not None or self.session.state.reconciliations:
            raise NamingSessionError("reconciliation_required")
        if not isinstance(values, LibraryEditValues):
            raise TypeError("Expected LibraryEditValues")
        candidate = replace(library, templates=values.templates,
                            default_template_id=values.default_template_id,
                            artist_aliases=values.artist_aliases,
                            title_cleanup_rules=values.title_cleanup_rules)
        self._apply(candidate)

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

    def update_rules(self, *, artist_aliases: tuple[ArtistAliasRule, ...],
                     title_cleanup_rules: tuple[TitleCleanupRule, ...]) -> None:
        """Validate both raw rule tuples, then update the complete draft once.

        Preserves pending template edits and the Session's original CAS base.
        This does not save, reload, normalize persisted spelling, or activate.
        """
        candidate = replace(self._draft(), artist_aliases=artist_aliases,
                            title_cleanup_rules=title_cleanup_rules)
        self._apply(candidate)

    def update_forms(self, *, template_operation: TemplateFormOperation,
                     artist_aliases: tuple[ArtistAliasRule, ...],
                     title_cleanup_rules: tuple[TitleCleanupRule, ...],
                     template_id: str | None = None, name: str | None = None,
                     template: str | None = None) -> str | None:
        """Apply one optional template edit and both rule tuples as one draft.

        ADD may generate a custom ID; EDIT requires an explicit existing ID.
        Both require a complete name/body. UNCHANGED rejects template fields.
        Returns the affected template ID (None for UNCHANGED), not activation.
        All intermediate Core models are local; only the final candidate is
        applied. No IO, rebase, revision assignment, or configuration activation.
        """
        library = self._draft()
        if not isinstance(template_operation, TemplateFormOperation):
            raise NamingSessionError("invalid_template_operation")
        affected_id = None
        if template_operation is TemplateFormOperation.UNCHANGED:
            if any(value is not None for value in (template_id, name, template)):
                raise NamingSessionError("unexpected_template_fields")
        else:
            target = ("custom." + uuid4().hex
                      if template_operation is TemplateFormOperation.ADD and template_id is None
                      else template_id)
            # TemplateDefinition enforces complete input even though the pure
            # edit_template API otherwise treats None name/body as unchanged.
            definition = TemplateDefinition(target, name, template)
            if template_operation is TemplateFormOperation.ADD:
                library = library.add_template(definition)
            else:
                library = library.edit_template(definition.id,
                    display_name=definition.display_name, template=definition.template)
            affected_id = definition.id
        candidate = replace(library, artist_aliases=artist_aliases,
                            title_cleanup_rules=title_cleanup_rules)
        self._apply(candidate)
        return affected_id

    def update_template_forms(self, edits: tuple[TemplateWorkingCopy, ...], *,
                              artist_aliases, title_cleanup_rules):
        """Validate every working template and both rule pages before one mutation."""
        library = self._draft()
        if not isinstance(edits, tuple):
            raise TypeError("Expected immutable template edits")
        definitions = {entry.id: entry for entry in library.templates}
        seen = set()
        for entry in edits:
            if not isinstance(entry, TemplateWorkingCopy):
                raise TypeError("Expected TemplateWorkingCopy")
            if entry.id.startswith("builtin."):
                raise NamingLibraryError("protected_template", "內建範本不可修改。", field="templates")
            if entry.id in seen or entry.is_new and entry.id in definitions:
                raise NamingLibraryError("duplicate_template_id", f"重複的範本 ID：{entry.id}", field="templates")
            if not entry.is_new and entry.id not in definitions:
                raise NamingLibraryError("missing_template", f"範本已不存在：{entry.id}", field="templates")
            seen.add(entry.id)
            try:
                definitions[entry.id] = TemplateDefinition(entry.id, entry.display_name, entry.template)
            except NamingLibraryError as error:
                raise NamingLibraryError(error.code,
                    f"範本「{entry.display_name or '未命名範本'}」[{entry.id}]：{error.field} · {error}",
                    field=f"templates[{entry.id}].{error.field}", issues=error.issues) from error
        try:
            candidate = replace(library, templates=tuple(definitions.values()),
                                artist_aliases=artist_aliases, title_cleanup_rules=title_cleanup_rules)
        except NamingLibraryError as error:
            if error.code != "duplicate_template_name":
                raise
            # Core decides validity; this lookup only identifies the conflicting UI rows.
            groups = {}
            for entry in (*(item for item in library.available_templates if item.id.startswith("builtin.")), *definitions.values()):
                groups.setdefault(normalize("NFC", entry.display_name).casefold(), []).append(entry)
            conflicts = [f"{entry.display_name} [{entry.id}]" for group in groups.values()
                         if len(group) > 1 for entry in group]
            raise NamingLibraryError(error.code, "範本名稱重複：" + "、".join(conflicts),
                                     field="templates.display_name") from error
        self._apply(candidate)

    def delete(self, template_id, *, replacement_default_id=None):
        library = self._draft()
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
            new_result = self.last_result is not state.outcomes[-1]
            self.last_result = state.outcomes[-1]
            self.last_result_current = (
                request.draft_generation == state.draft_generation)
            if new_result:
                self.terminal.emit(ManagerTerminalNotice(self.owner_id, self.last_result))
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
        self._close_in_progress = False
        self._close_generation = 0
        self._form_generation = 0
        self._confirmation_generation = 0
        self._confirming = False
        self._applying = False
        self._rules_base = ((), ())
        self._rules_token = None
        self._validation_feedback = None
        self.setWindowTitle("管理範本與規則")
        self.resize(900, 600)
        self.list = QListWidget()
        self.name_edit = QLineEdit()
        self.template_edit = QLineEdit()
        self.name_edit.setPlaceholderText("輸入自訂範本名稱")
        self.template_edit.setPlaceholderText("輸入檔名格式，例如：【{artist}】 {title}")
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
        self.tabs = QTabWidget(self)
        template_page = QWidget(self.tabs)
        template_layout = QVBoxLayout(template_page)
        template_layout.addWidget(self.list)
        template_layout.addLayout(form)
        template_actions = QHBoxLayout()
        template_layout.addLayout(template_actions)
        self.alias_editor = SharedRulesEditor(parent=self.tabs)
        self.cleanup_editor = SharedRulesEditor(cleanup=True, parent=self.tabs)
        self.tabs.addTab(template_page, "範本")
        self.tabs.addTab(self.alias_editor, "藝人別名")
        self.tabs.addTab(self.cleanup_editor, "標題清理")
        root.addWidget(self.tabs)
        root.addWidget(self.draft_label)
        actions = QHBoxLayout()
        for attribute, label, action in (
            ("add_button", "新增", self.begin_add),
            ("copy_button", "複製", self.copy_selected),
            ("apply_button", "套用所有表單至草稿", self.apply_form),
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
            (template_actions if attribute in ("add_button", "copy_button", "delete_button") else actions).addWidget(button)
        root.addWidget(self.status_label)
        root.addLayout(actions)
        self.list.currentItemChanged.connect(self._selection_changed)
        self.name_edit.textChanged.connect(self._form_edited)
        self.template_edit.textChanged.connect(self._form_edited)
        self.alias_editor.changed.connect(self._form_edited)
        self.cleanup_editor.changed.connect(self._form_edited)
        host.changed.connect(self.refresh)
        self.refresh()

    @property
    def template_form_dirty(self):
        return (self.name_edit.text(), self.template_edit.text()) != self._form_base

    @property
    def rules_dirty(self):
        return (self.alias_editor.rules, self.cleanup_editor.rules) != self._rules_base

    @property
    def form_dirty(self):
        return self.template_form_dirty or self.rules_dirty

    def _form_edited(self, *args):
        self._form_generation += 1
        if self._validation_feedback is not None:
            self._validation_feedback = None
            self._render_status()
        self._update_actions()

    def _close_form_checkpoint(self):
        return (self.name_edit.text(), self.template_edit.text(), self._form_base,
                self._selected_id, self._adding, self._close_accepted,
                self._close_in_progress, self._close_generation, self._form_generation,
                self.alias_editor.rules, self.cleanup_editor.rules, self._rules_base,
                self._form_token, self._rules_token, self._confirming,
                self._confirmation_generation, self._applying)

    @property
    def close_in_progress(self):
        """Readonly observation; closing confirmation is not Host sealing."""
        return self._close_in_progress or self._confirming or self._applying

    def close_preflight(self):
        """No prompts/discard; future Window coordination must include this view."""
        return self.host.close_preflight(dialog=self)

    def _confirm(self, reason):
        if self._confirming:
            return False
        self._confirming = True
        self._confirmation_generation += 1
        host, state = self.host, self.host.session.state
        checkpoint = self._close_form_checkpoint()
        try:
            consent = self._question(reason) if self._ask is None else self._ask(reason)
            current = (isValid(self) and isValid(host) and self.host is host
                       and host.session.state is state and checkpoint == self._close_form_checkpoint()
                       and not host._closing and host._close_reservation is None)
            if not current and isValid(self):
                self.status_label.setText("form_changed: 確認期間輸入或來源已改變；請重新確認。")
            return bool(consent) and current
        finally:
            self._confirming = False
            self._recover_actions_after_guard()

    def _recover_actions_after_guard(self):
        # Outer close/apply cleanup owns recovery while its guard is active.
        # Recompute availability only; never refresh forms or mutate Session.
        if (isValid(self) and not self._close_accepted and not self.close_in_progress
                and isValid(self.host)):
            self._update_actions()

    @Slot()
    def _recover_delivery(self):
        self._run(self.host.recover_delivery)

    def _question(self, reason):
        messages = {
            "form": "範本表單尚未套用。放棄範本表單並繼續？其他分頁修改會保留。",
            "reload": "重新讀取會保留未保存草稿，不會自動合併或捨棄。繼續？",
            "discard": "放棄本地表單與 Library 草稿修改？已提交的資料不會撤銷。",
            "unknown": "仍有未解決的提交結果；關閉後 host 會保留記錄。確定關閉？",
        }
        return QMessageBox.question(self, "確認", messages[reason],
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _error(self, error):
        code = getattr(error, "code", "unexpected_error")
        issues = getattr(error, "issues", ())
        message = _MESSAGES.get(code, str(error))
        if isinstance(error, NamingLibraryError) and error.field == "artist_aliases":
            for issue in issues:
                if getattr(issue, "code", None) == "duplicate_source":
                    index = getattr(issue, "rule_index", None)
                    row = f"第 {index + 1} 列的" if type(index) is int and index >= 0 else ""
                    message = f"藝人別名來源名稱衝突：{row}來源已對應到不同目標，請修改來源或目標。"
                    break
        self.status_label.setText(f"{code}: {message}")
        self.status_label.setToolTip(str(error) + "\n" + "\n".join(str(x) for x in issues))

    def _feedback_source(self):
        return (self._form_generation, self._selected_id, self._adding,
                self.name_edit.text(), self.template_edit.text(), self._form_base,
                self.alias_editor.rules, self.cleanup_editor.rules, self._rules_base,
                self._current_form_token())

    def _run(self, action):
        try:
            return action()
        except (NamingLibraryError, NamingSessionError, RuntimeError, ValueError, TypeError) as error:
            self._error(error)
            # Keep only presentation data, not an exception traceback retaining this view.
            self._validation_feedback = ((self._feedback_source(), self.host.session.state,
                                          self.host.last_result, self.status_label.text(),
                                          self.status_label.toolTip())
                                         if isinstance(error, NamingLibraryError) else None)
            self._update_actions()
            return None

    def _discard_form(self):
        return not self.template_form_dirty or self._confirm("form")

    def _editable(self):
        return (isValid(self) and not self.close_in_progress and self.host.terminal_owner_available
                and isinstance(self.host.session.state.library, LoadedNamingLibrary))

    def _require_editable(self):
        if not self._editable():
            raise NamingSessionError("busy" if self.close_in_progress or self.host.session.state.pending else "owner_unavailable")

    def _sync_rules(self):
        library = self.host.library
        self._rules_base = (library.artist_aliases, library.title_cleanup_rules) if library is not None else ((), ())
        self._rules_token = self._current_form_token()
        self.alias_editor.set_rules(self._rules_base[0])
        self.cleanup_editor.set_rules(self._rules_base[1])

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
        if self._close_accepted or self._refreshing or current is None:
            return
        requested_id = current.data(Qt.ItemDataRole.UserRole)
        if not self._editable() or not self._discard_form():
            with QSignalBlocker(self.list):
                for row in range(self.list.count()):
                    if self.list.item(row).data(Qt.ItemDataRole.UserRole) == self._selected_id:
                        self.list.setCurrentRow(row)
                        break
            return
        self._form_generation += 1
        self._show_entry(requested_id)
        self.refresh()

    def _template_list_entries(self):
        return self.host.library.available_templates

    def _template_list_label(self, entry):
        kind = "內建" if entry.id.startswith("builtin.") else "自訂"
        return f"[{kind}] {entry.display_name}"

    def _reset_template_edits(self):
        """Hook for view-local text after a confirmed discard or adoption."""

    def refresh(self):
        library = self.host.library
        state = self.host.session.state
        result = self.host.last_result
        if not self.rules_dirty:
            self._sync_rules()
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
                valid_ids = {entry.id for entry in library.available_templates}
                for entry in self._template_list_entries():
                    item = QListWidgetItem(self._template_list_label(entry))
                    item.setData(Qt.ItemDataRole.UserRole, entry.id)
                    self.list.addItem(item)
                    if entry.id == self._selected_id:
                        self.list.setCurrentItem(item)
                    elif entry.id in valid_ids:
                        self.replacement_combo.addItem(entry.display_name, entry.id)
                if self._selected_id is None and not self._adding and not self._selection_missing:
                    self._show_entry(library.available_templates[0].id)
                    self.list.setCurrentRow(0)
                index = self.replacement_combo.findData(replacement)
                self.replacement_combo.setCurrentIndex(max(index, 0))
        self._refreshing = False
        self._render_status()
        self._update_actions()

    def _render_status(self):
        """Present diagnostics only for their original inputs and Host observation."""
        state = self.host.session.state
        result = self.host.last_result
        feedback = self._validation_feedback
        if feedback is not None and (feedback[0] != self._feedback_source()
                or feedback[1] is not state or feedback[2] is not result):
            self._validation_feedback = feedback = None
        self.status_label.setToolTip("")
        if self.host.delivery_failure is not None:
            self.status_label.setText("delivery_failure: 結果交付失敗；不能重新提交保存。")
            self.status_label.setToolTip(self.host.delivery_failure)
        elif state.pending is not None:
            self.status_label.setText("背景操作中；取消請求不代表已停止或未提交。")
        elif feedback is not None:
            self.status_label.setText(feedback[3])
            self.status_label.setToolTip(feedback[4])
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

    def _update_actions(self):
        state = self.host.session.state
        idle = state.pending is None
        loaded = isinstance(state.library, LoadedNamingLibrary) and self.host.library is not None
        editable = self._editable() and loaded
        self.alias_editor.setEnabled(editable)
        self.cleanup_editor.setEnabled(editable)
        revision = state.library.token.revision if isinstance(state.library, LoadedNamingLibrary) else "—"
        form_status = ("正在新增自訂範本：請填寫名稱與檔名格式" if self._adding else
                       '未套用' if self.form_dirty else '無修改')
        self.draft_label.setText(
            f"已讀取 revision：{revision} · 表單：{form_status} · "
            f"Library 草稿：{'未保存' if self.host.dirty else '無修改'}")
        builtin = self._selected_id is not None and self._selected_id.startswith("builtin.")
        form_editable = editable and (self._adding or self._selected_id is not None)
        self.list.setEnabled(editable)
        self.name_edit.setReadOnly(not form_editable or builtin and not self._adding)
        self.template_edit.setReadOnly(not form_editable or builtin and not self._adding)
        self.add_button.setEnabled(editable)
        self.copy_button.setEnabled(editable and self._selected_id is not None)
        self.apply_button.setEnabled(editable and self.form_dirty)
        self.delete_button.setEnabled(editable and self._selected_id is not None and not builtin)
        self.save_button.setEnabled(editable and (self.host.dirty or self.form_dirty) and not state.reconciliations)
        self.reload_button.setEnabled(idle)
        self.reset_button.setEnabled(editable and all(x.observed == state.library for x in state.reconciliations))
        self.replacement_combo.setEnabled(editable)
        self.delivery_button.setEnabled(self.host.undelivered_result is not None)

    def begin_add(self):
        if not self._editable():
            self._error(NamingSessionError("busy"))
            return
        if not self._discard_form():
            return
        self._selected_id = None
        self._selection_missing = False
        self._adding = True
        self._form_base = ("", "")
        self._form_token = self._current_form_token()
        self._form_generation += 1
        with QSignalBlocker(self.name_edit), QSignalBlocker(self.template_edit):
            self.name_edit.clear()
            self.template_edit.clear()
        self.refresh()
        self.name_edit.setFocus()

    def apply_form(self):
        return self._run(self._apply_forms)

    def _apply_forms(self, *, save=False):
        self._require_editable()
        if self._selection_missing and not self.form_dirty:
            raise NamingSessionError("missing_template")
        state, generation, host = self.host.session.state, self._form_generation, self.host
        library = host.library
        if self.template_form_dirty or self._adding:
            if self._form_token != self._current_form_token():
                raise NamingSessionError("reload_required")
            if not self._adding:
                definition = library.resolve_template(self._selected_id)
                if (definition.display_name, definition.template) != self._form_base:
                    raise NamingSessionError("reload_required")
            operation = TemplateFormOperation.ADD if self._adding else TemplateFormOperation.EDIT
            template_args = dict(name=self.name_edit.text(), template=self.template_edit.text())
            if not self._adding:
                template_args["template_id"] = self._selected_id
        else:
            operation, template_args = TemplateFormOperation.UNCHANGED, {}
        if (self.rules_dirty and (self._rules_token != self._current_form_token()
                or (library.artist_aliases, library.title_cleanup_rules) != self._rules_base)):
            raise NamingSessionError("reload_required")
        aliases, cleanup = self.alias_editor.rules, self.cleanup_editor.rules
        self._applying = True
        try:
            selected = host.update_forms(template_operation=operation, artist_aliases=aliases,
                                         title_cleanup_rules=cleanup, **template_args)
            after = host.session.state
            if (not isValid(self) or self.host is not host or not host.terminal_owner_available
                    or generation != self._form_generation
                    or after.draft_generation != state.draft_generation + 1
                    or after.library is not state.library):
                raise NamingSessionError("form_changed")
            self._sync_rules()
            if selected is not None:
                self._show_entry(selected)
            elif self._selected_id is not None:
                self._show_entry(self._selected_id)
            if save:
                host.save()
            return True
        finally:
            self._applying = False
            if isValid(self):
                self.refresh()

    def copy_selected(self):
        if not self._editable() or not self._discard_form():
            return
        def copy():
            entry = self.host.library.resolve_template(self._selected_id)
            selected = self.host.copy(entry.id, entry.display_name + "（複本）")
            self._show_entry(selected)
            self.refresh()
        self._run(copy)

    def delete_selected(self):
        if not self._editable() or not self._discard_form():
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
        def save():
            self._require_editable()
            if self.host.session.state.reconciliations:
                raise NamingSessionError("reconciliation_required")
            if self.form_dirty:
                return self._apply_forms(save=True)
            return self.host.save()
        self._run(save)

    def reload(self):
        if self.close_in_progress:
            return
        if (self.form_dirty or self.host.dirty) and not self._confirm("reload"):
            return
        self._run(self.host.reload)

    def use_loaded_library(self):
        if self.close_in_progress:
            return
        if (self.form_dirty or self.host.dirty) and not self._confirm("discard"):
            return
        def reset():
            generation = self._form_generation
            before = self.host.session.state
            self._applying = True
            try:
                self.host.use_loaded_library()
            finally:
                self._applying = False
            after = self.host.session.state
            if (generation != self._form_generation or not self.host.terminal_owner_available
                    or after.draft_generation != before.draft_generation + 2
                    or after.library is not before.library
                    or after.library_draft is None
                    or after.library_draft.library is not before.library.library):
                raise NamingSessionError("form_changed")
            self._reset_template_edits()
            self._selected_id = None
            self._selection_missing = False
            self._adding = False
            self._form_base = ("", "")
            with QSignalBlocker(self.name_edit), QSignalBlocker(self.template_edit):
                self.name_edit.clear()
                self.template_edit.clear()
            self._sync_rules()
            self.refresh()
        self._run(reset)

    def done(self, result):
        # All ordinary accept/reject/Escape/X routes share this nonblocking guard.
        if self.close_in_progress:
            return
        self._close_in_progress = True
        self._close_generation += 1
        try:
            self._close_accepted = False
            if self.host._close_reservation is not None:
                self.status_label.setText("正在協調關閉；請待核對完成後再關閉此視窗。")
                return
            if not self.host.session.request_close():
                self.status_label.setText("已請求取消；仍須等待背景操作的最終結果後才能關閉。")
                return
            if self.host.session.state.reconciliations and not self._confirm("unknown"):
                return
            if (self.form_dirty or self.host.dirty) and not self._confirm("discard"):
                return
            generation = self._form_generation
            before = self.host.session.state
            self.host.discard_local_changes()
            if (generation != self._form_generation or not self.host.terminal_owner_available
                    or self.host.session.state.draft_generation != before.draft_generation + 1):
                return
            self._reset_template_edits()
            self._selected_id = None
            self._selection_missing = False
            self._adding = False
            self._form_base = ("", "")
            with QSignalBlocker(self.name_edit), QSignalBlocker(self.template_edit):
                self.name_edit.clear()
                self.template_edit.clear()
            self._sync_rules()
            self.refresh()
            super().done(result)
            self._close_accepted = True
        finally:
            self._close_in_progress = False
            self._recover_actions_after_guard()

    def closeEvent(self, event):
        self.reject()
        if self._close_accepted:
            event.accept()
        else:
            event.ignore()

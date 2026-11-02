"""First connection UI; all persistence and activation belong to the Window Host."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)
from shiboken6 import isValid

from music_renamer_core.naming_library_store import MissingNamingLibrary, NamingLibraryStoreError
from .controller import BusyTask, NamingReadiness
from .naming_application import InitializationPhase, SelectionPhase
from .naming_binding import LoadedNamingBinding, MissingNamingBinding, NamingMode
from .naming_session import Operation, Outcome, Resource


def _error_guidance(code, context, *, outcome=None):
    """Describe structured evidence only; this function grants no operation."""
    label = {
        "preview": "Library 預覽讀取", "initialize": "Library 建立",
        "handoff": "建立後的預覽讀取", "binding": "Binding 保存",
        "review": "來源核對", "adoption": "工作配置採用",
    }.get(context, "連接操作")
    reason = {
        "unsupported_path": "路徑不受支援；請核對本機絕對路徑，勿使用 UNC 或連結路徑。",
        "unsupported_filesystem": "檔案系統不受支援；請選擇受支援的本機磁碟。",
        "unsupported_platform": "目前平台不支援此 Store 操作。",
        "path_unavailable": "無法取得指定路徑；請確認磁碟與路徑是否可用。",
        "unsupported_schema": "設定檔版本不受支援；請確認檔案與程式版本相容，不要手動改寫 schema。",
        "invalid_document": "設定檔內容無效；請保留原檔並核對來源，不要覆寫。",
        "permission_denied": "存取權限不足；請核對路徑與檔案存取權限。",
        "io_error": "檔案讀寫未完成；請核對路徑、磁碟及檔案可讀性。",
        "missing": "所需來源已不存在；不會自動建立替代檔案。",
        "already_exists": "目標已存在；不會覆寫既有檔案。",
        "stale_binding": "Binding 已與原核對版本不同；不可覆寫較新的設定。",
        "stale_save": "Library 已與原核對版本不同；不可覆寫較新的內容。",
        "busy": "來源鎖定或操作忙碌；請先等待目前操作完成。",
        "lock_timeout": "等待來源鎖定逾時；請先確認其他操作是否完成。",
        "cancelled_read": "讀取已取消，沒有取得可供此步驟使用的新讀取結果。",
        "cancelled_before_commit": "操作在提交前取消。",
        "candidate_preview_required": "原 Preview 已不符合目前操作條件。",
        "missing_preview_required": "需要目前有效且確認不存在的 Library Preview。",
        "connection_review_required": "原 Review 已不符合目前採用或核對條件。",
        "owner_unavailable": "原操作視窗或來源已失效。",
        "media_busy": "音訊作業尚未完成，目前不能進行此步驟。",
        "reconciliation_required": "仍有未解決結果，必須先核對來源。",
        "submission_failed": "背景工作未能正常送出；請核對目前操作狀態。",
        "commit_outcome_unknown": "無法確認寫入是否已提交。",
    }.get(code, "未能辨識此錯誤原因；請保留原始 code 與目前狀態。")
    if outcome is Outcome.UNKNOWN:
        result = "結果不確定（UNKNOWN），可能已寫入。"
        next_step = "不要再次建立或保存；僅使用介面允許的唯讀核對，否則重新啟動後核對。核對不證明原提交成功，也不代表已採用。"
    else:
        result = "本操作未提交（NOT_COMMITTED）。" if outcome is Outcome.NOT_COMMITTED else ""
        next_step = {
            "preview": "請核對來源，或使用仍可用的選擇來源入口。讀取不會自動建立 Library。",
            "initialize": "請保留結果，重新啟動後核對指定路徑；不會自動重建或刪除檔案。",
            "handoff": "已建立的 Library 保留；請重新啟動後核對並明確選擇既有 Library，不要重建。",
            "binding": "請使用介面允許的「重新核對來源」，否則重新啟動後核對 Binding；不重送保存，也不自動採用。",
            "review": "核對未完成不代表已採用；請核對來源及已保存 Binding，僅使用介面允許的核對操作。",
            "adoption": "本次未取得採用成功確認；請核對目前工作配置與 Review，不要把保存連接當成已採用。",
        }.get(context, "請核對目前狀態與已保存來源；不會自動重送或回復。")
    if code in ("cancelled_read", "cancelled_before_commit"):
        next_step += "取消請求本身不保證未寫入；已提交的 Library／Binding 不會撤銷。"
    return f"{label}：{code}\n{result}{reason}\n{next_step}"


class SharedLibraryDialog(QDialog):
    """A disposable view, never a Store/Session/terminal owner."""

    def __init__(self, host, parent):
        super().__init__(parent)
        self.host = host
        self._controller = host.controller
        self._session = host.session
        self._confirming = False
        self._completed = False
        self._attempt = 0
        self._source_key = None
        self._error_state = None
        self._feedback_key = None
        self._path_intent = "new" if host.initialization_observation is not None else "existing"
        preview = host.candidate_preview
        self._path_source = self._preview_source(preview) if preview is not None else None
        self._requesting_path = False
        self.setWindowTitle("共享命名設定 — 建立或連接 Library")
        self.resize(680, 560)
        self.browse_button = QPushButton("選擇既有 Library…")
        self.new_button = QPushButton("建立新 Library…")
        self.initialize_button = QPushButton("確認建立…")
        self.template_combo = QComboBox()
        self.template_combo.setPlaceholderText("請明確選擇範本（不使用預設選取）")
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.error_label = QLabel()
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        self.save_button = QPushButton("保存連接…")
        self.reload_button = QPushButton("重新核對來源")
        self.adopt_button = QPushButton("採用工作配置…")
        self.later_button = QPushButton("稍後採用")
        self.cancel_button = QPushButton("取消連接流程…")
        self.close_button = QPushButton("關閉")
        layout = QVBoxLayout(self)
        layout.addWidget(self.browse_button)
        layout.addWidget(self.new_button)
        layout.addWidget(self.initialize_button)
        layout.addWidget(self.status_label)
        layout.addWidget(self.template_combo)
        layout.addWidget(self.details)
        layout.addWidget(self.error_label)
        actions = QHBoxLayout()
        for button in (self.save_button, self.reload_button, self.adopt_button,
                       self.later_button, self.cancel_button, self.close_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.browse_button.clicked.connect(self._browse)
        self.new_button.clicked.connect(self._browse_new)
        self.initialize_button.clicked.connect(self._initialize)
        self.template_combo.currentIndexChanged.connect(self.refresh)
        self.save_button.clicked.connect(self._save)
        self.reload_button.clicked.connect(self._reload)
        self.adopt_button.clicked.connect(self._adopt)
        self.later_button.clicked.connect(self._later)
        self.cancel_button.clicked.connect(self._cancel)
        self.close_button.clicked.connect(self.reject)
        host.changed.connect(self.refresh)

    @property
    def close_in_progress(self):
        return self._confirming

    def invalidate_confirmation(self):
        self._attempt += 1

    def _alive(self, *, closing=False):
        if not isValid(self):
            return False
        window = self.parent()
        return (isValid(self) and not self._completed and isValid(self.host)
            and window is not None and isValid(window)
            and window.shared_library_dialog is self and window.naming_host is self.host
            and window.controller is self._controller and self.host.controller is self._controller
            and self.host.session is self._session
            and not window._exit_accepted and (closing or not window._close_in_progress))

    def _new_available(self):
        state, controller = self.host.session.state, self.host.controller
        binding = state.binding
        init = self.host.initialization_observation
        return (self._alive() and not self._confirming and not self._requesting_path
            and self.host.selection_owner_available
            and (init is None or init.phase is InitializationPhase.READY)
            and controller.naming_configuration is None
            and controller.naming_readiness is NamingReadiness.LEGACY_READY
            and controller.busy_task is BusyTask.NONE and state.pending is None
            and state.binding_draft is None and state.library_draft is None and not state.reconciliations
            and (isinstance(binding, MissingNamingBinding) or isinstance(binding, LoadedNamingBinding)
                 and binding.binding.mode is NamingMode.LEGACY_LOCAL))

    def _checkpoint(self):
        c, h = self.host.controller, self.host
        return (self._attempt, h.session, h.session.state, c, c.input_revision, c.naming_generation,
                c.naming_configuration, c.busy_task, h.candidate_preview,
                h.connection_observation, self.template_combo.currentData(),
                self._path_intent, self._path_source, h.initialization_observation)

    def _question(self, kind):
        text = {
            "binding": "保存連接後，這份 Shared Library 將成為下次啟動時的設定來源。"
                       "即使本次尚未完成採用，下次仍可能自動啟用 Shared。",
            "adoption": "採用後會替換目前工作中的 Template、Artist Aliases、Title Cleanup Rules；"
                        "Extraction 保持本機設定，原 Legacy settings 不會刪除或覆寫。",
            "cancel": "取消連接流程不會撤銷已保存的 Binding；下次啟動仍可能自動啟用 Shared。"
                      "取消後可能需要重新啟動，不能直接重試保存。",
            "initialize": "將在指定路徑建立新的 Shared Library，初始內容為正式 NamingLibrary()。"
                          "不匯入本機設定、不自動選擇範本、不保存 Binding，也不立即改變目前工作配置。",
            "cancel_initialize": "取消建立流程不代表 Library 一定不存在；已建立的 Library 不會刪除或撤銷。"
                                 "不確定或未完成的結果請重新啟動後核對，不會自動重試。",
        }[kind]
        return QMessageBox.question(self, "確認共享命名操作", text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _confirmed(self, kind):
        if not self._alive() or self._confirming:
            return False
        checkpoint = self._checkpoint()
        self._confirming = True
        self.refresh()
        try:
            answer = self._question(kind)
            return answer is True and self._alive() and self._checkpoint() == checkpoint
        finally:
            self._confirming = False
            if isValid(self) and not self._completed:
                self.refresh()

    def _failure(self, error, context):
        if self._alive():
            self.refresh()
            self._error_state = self._feedback_key
            self.error_label.setText(_error_guidance(getattr(error, "code", "unexpected_error"), context))

    def _browse(self):
        self._pick_path(new=False)

    def _browse_new(self):
        self._pick_path(new=True)

    def _pick_path(self, *, new):
        if not self._new_available():
            return
        checkpoint = self._checkpoint()
        self._confirming = True
        self.refresh()
        try:
            if new:
                path, _ = QFileDialog.getSaveFileName(self, "建立新 Shared Library", "", "JSON (*.json);;所有檔案 (*)",
                    options=QFileDialog.Option.DontConfirmOverwrite)
            else:
                path, _ = QFileDialog.getOpenFileName(self, "選擇既有 Shared Library", "", "JSON (*.json);;所有檔案 (*)")
            valid = self._alive() and self._checkpoint() == checkpoint
        finally:
            self._confirming = False
            if isValid(self) and not self._completed:
                self.refresh()
        if path and valid:
            self.preview_path(path, new=new)

    def preview_path(self, path, *, new=False):
        """The file picker and tests share the same guarded Host entry."""
        if not self._new_available():
            return
        controller, session = self._controller, self._session
        checkpoint = (self._attempt, controller.input_revision, controller.naming_generation)
        state = session.state
        self._requesting_path = True
        try:
            # Host notifications may run synchronously, including terminal delivery.
            # No Preview gains this request's UI intent before admission returns.
            self.refresh()
            if (not self._alive() or session.state is not state
                    or checkpoint != (self._attempt, controller.input_revision, controller.naming_generation)):
                return
            identity = self.host.request_candidate_preview(path)
            preview = self.host.candidate_preview
            current = session.state
            request = preview.result.request if preview is not None and preview.result is not None else current.pending
            if (self._alive() and checkpoint == (self._attempt, controller.input_revision, controller.naming_generation)
                    and preview is not None and preview.intent_id == identity
                    and preview.owner_id == self.host.owner_id and preview.session_id == id(session)
                    and preview.path == current.library_path and preview.phase != "obsolete"
                    and request is not None and request.operation_id == preview.operation_id
                    and request.path == preview.path and request.binding_generation == current.binding_generation
                    and request.draft_generation == current.draft_generation):
                self._path_intent = "new" if new else "existing"
                self._path_source = self._preview_source(preview)
        except (ValueError, RuntimeError, NamingLibraryStoreError) as error:
            self._failure(error, "preview")
        finally:
            self._requesting_path = False
            if self._alive():
                self.refresh()

    def _preview_source(self, preview):
        c, state = self._controller, self._session.state
        return (preview.intent_id, preview.path, c.input_revision, c.naming_generation,
                state.binding_generation, state.draft_generation)

    def _initialize_available(self):
        if not self._new_available() or self._path_intent != "new":
            return False
        state, preview = self.host.session.state, self.host.candidate_preview
        return (self.host.connection_observation is None and preview is not None
            and self._path_source == self._preview_source(preview)
            and preview.phase == "ready" and preview.result is not None
            and preview.result.request.binding_generation == state.binding_generation
            and preview.result.request.draft_generation == state.draft_generation
            and isinstance(preview.result.observation, MissingNamingLibrary)
            and preview.result.observation is state.library
            and state.library_path == preview.path and bool(state.outcomes)
            and state.outcomes[-1] is preview.result)

    def _initialize(self):
        if not self._initialize_available():
            return
        preview = self.host.candidate_preview
        if not self._confirmed("initialize"):
            return
        if not self._initialize_available() or self.host.candidate_preview != preview:
            return
        try:
            self.host.request_library_initialization(preview.intent_id, confirm_initialize=True)
        except (ValueError, RuntimeError, NamingLibraryStoreError) as error:
            self._failure(error, "initialize")
        if self._alive():
            self.refresh()

    def _catalog_available(self, preview):
        if self._requesting_path or preview is None or not preview.eligible:
            return False
        if self._path_intent == "existing":
            return self._path_source == self._preview_source(preview)
        init = self.host.initialization_observation
        return (init is not None and init.phase is InitializationPhase.READY
            and init.candidate_id == preview.intent_id and init.path == preview.path
            and preview.loaded is not None and preview.loaded.token.path == init.path
            and self.host.session.state.library is preview.loaded
            and not self.host.session.state.reconciliations)

    def _initialization_owns_operation(self):
        """Match live request/child identity, never merely retained creation history."""
        init, preview = self.host.initialization_observation, self.host.candidate_preview
        if init is None or self.host.connection_observation is not None:
            return False
        pending = self.host.session.state.pending
        return ((pending is not None and pending == init.request)
            or (preview is not None and init.candidate_id == preview.intent_id
                and preview.path == init.path and (pending is None
                    or pending.operation_id == preview.operation_id))
            or (pending is None and init.phase in (InitializationPhase.INITIALIZING, InitializationPhase.HANDOFF)))

    def _cancel_current(self):
        view = self.host.connection_observation
        if view is not None:
            self.host.cancel_library_connection(view.connection_id)
        elif self._initialization_owns_operation():
            self.host.cancel_library_initialization(self.host.initialization_observation.initialization_id)
        else:
            self.host.cancel_candidate_preview()

    def _save(self):
        if not self._new_available():
            return
        preview, selected = self.host.candidate_preview, self.template_combo.currentData()
        if not self._catalog_available(preview) or selected is None:
            return
        if not self._confirmed("binding"):
            return
        current = self.host.candidate_preview
        if (not self._new_available() or not self._catalog_available(current)
                or current != preview or self.template_combo.currentData() != selected):
            return
        try:
            self.host.request_library_connection(current.intent_id, selected)
        except (ValueError, RuntimeError) as error:
            self._failure(error, "binding")
        if self._alive():
            self.refresh()

    def _adopt_available(self, view):
        return (self._alive() and not self._confirming and view is not None
            and view.phase is SelectionPhase.REVIEW_READY and view.review_library is not None
            and view.committed_save is not None and view.committed_save.outcome is Outcome.COMMITTED
            and not view.unresolved and view.pending is None
            and self.host.controller.busy_task is BusyTask.NONE and self.host.selection_owner_available)

    def _adopt(self):
        view = self.host.connection_observation
        if not self._adopt_available(view) or not self._confirmed("adoption"):
            return
        current = self.host.connection_observation
        if current != view or not self._adopt_available(current):
            return
        try:
            self.host.adopt_library_connection(current.review_id, confirm_replace_working_configuration=True)
        except (ValueError, RuntimeError) as error:
            self._failure(error, "adoption")
            return
        if self._alive():
            self._complete(QDialog.DialogCode.Accepted)

    def _reload(self):
        if not self._alive() or self._confirming or not self.reload_button.isEnabled():
            return
        view = self.host.connection_observation
        if view is None:
            return
        try:
            self.host.reload_connection_sources(view.connection_id)
        except (ValueError, RuntimeError) as error:
            self._failure(error, "review")
        if self._alive():
            self.refresh()

    def _cancel(self):
        if not self._alive() or self._confirming:
            return
        view = self.host.connection_observation
        if view is None:
            if self._initialization_owns_operation() and self._confirmed("cancel_initialize"):
                self._cancel_current()
                self.refresh()
            return
        if view.phase in (SelectionPhase.ACTIVATED, SelectionPhase.OBSOLETE):
            return
        if self._confirmed("cancel"):
            current = self.host.connection_observation
            if current is not None and current.connection_id == view.connection_id:
                self.host.cancel_library_connection(current.connection_id)
                self.refresh()

    def _later(self):
        view = self.host.connection_observation
        if self._alive() and not self._confirming and view is not None and view.pending is None:
            self._complete(QDialog.DialogCode.Rejected)

    def reject(self):
        self.done(QDialog.DialogCode.Rejected)

    def done(self, result):
        self._attempt += 1
        if not self._alive(closing=True) or self._confirming:
            return
        init = self.host.initialization_observation
        admitting = (init is not None and self._initialization_owns_operation()
            and init.phase in (InitializationPhase.INITIALIZING, InitializationPhase.HANDOFF))
        if self.host.session.state.pending is not None or admitting:
            self._cancel_current()
            self.refresh()
            return  # Terminal delivery still owns the real outcome; close again afterwards.
        if self.host.connection_observation is None:
            self._cancel_current()
        self._complete(result)

    def _complete(self, result):
        self._completed = True
        self.host.changed.disconnect(self.refresh)
        super().done(result)

    @staticmethod
    def _describe(loaded, selected):
        library = loaded.library
        lines = [f"Library：{loaded.token.path}", f"Revision：{loaded.token.revision}"]
        if selected is not None:
            definition = library.resolve_template(selected)
            lines += [f"範本：{definition.display_name}", f"ID：{definition.id}", f"格式：{definition.template}"]
        lines += ["Artist Aliases（原始順序／文字）："]
        lines += [f"{i}. {r.source!r} → {r.target!r}" for i, r in enumerate(library.artist_aliases, 1)] or ["（無）"]
        lines += ["Title Cleanup Rules（原始順序／文字）："]
        lines += [f"{i}. {r.kind.value}: {r.text!r}" for i, r in enumerate(library.title_cleanup_rules, 1)] or ["（無）"]
        return "\n".join(lines)

    def refresh(self):
        if not self._alive():
            return
        h, state = self.host, self.host.session.state
        view, preview = h.connection_observation, h.candidate_preview
        init = h.initialization_observation
        idle = state.pending is None and not self._confirming
        # Use already captured projections; feedback never queries another owner.
        self._feedback_key = (state, view, preview, init, self._path_intent, self._path_source,
                              self._controller.input_revision, self._controller.naming_generation,
                              self.template_combo.currentData())
        if self._error_state != self._feedback_key:
            self.error_label.clear()
        loaded = view.review_library if view else preview.loaded if self._catalog_available(preview) else None
        key = (("review", view.review_id) if view else
               ("preview", preview.intent_id, preview.result, loaded, self._path_intent) if preview else None)
        if key != self._source_key:
            blocker = QSignalBlocker(self.template_combo)
            self.template_combo.clear()
            if loaded is not None:
                for definition in loaded.library.available_templates:
                    self.template_combo.addItem(f"{definition.display_name} — {definition.id}", definition.id)
            self.template_combo.setCurrentIndex(self.template_combo.findData(view.selected_id) if view else -1)
            self._source_key = key
            del blocker
        self.template_combo.setEnabled(self._new_available() and self._catalog_available(preview))
        selected = view.selected_id if view else self.template_combo.currentData()
        self.details.setPlainText(self._describe(loaded, selected) if loaded else "")
        lines = []
        if init is not None:
            lines.append(f"建立路徑：{init.path}")
            lines.append({InitializationPhase.INITIALIZING: "正在建立 Library，等待 INITIALIZE terminal。",
                InitializationPhase.HANDOFF: "Library 已建立；正在交接 fresh Candidate。",
                InitializationPhase.LOADING_CANDIDATE: "Library 已建立；正在載入新的 Candidate Preview。",
                InitializationPhase.READY: "建立流程已取得 fresh Preview。",
                InitializationPhase.BLOCKED: "建立流程未完成。",
                InitializationPhase.CREATED_INCOMPLETE: "Library 已建立，但 handoff 未完成。"}[init.phase])
            if init.result is not None:
                lines.append({Outcome.COMMITTED: "Library 已確認 COMMITTED；不會刪除或 rollback。",
                    Outcome.NOT_COMMITTED: "Library 建立 NOT_COMMITTED；本操作未提交。",
                    Outcome.UNKNOWN: "Library 建立 UNKNOWN，可能已建立；不得直接重試。"}[init.result.outcome])
            if init.cancelled:
                lines.append("已要求取消；真實 terminal outcome 仍會保留。")
            if init.failure:
                terminal = init.result if init.result is not None and init.result.failure is init.failure else None
                context = "handoff" if init.result is not None and init.result.outcome is Outcome.COMMITTED else "initialize"
                lines.append(_error_guidance(init.failure.code, context,
                    outcome=terminal.outcome if terminal else None))
            if init.phase in (InitializationPhase.BLOCKED, InitializationPhase.CREATED_INCOMPLETE):
                lines.append("請重新啟動後核對指定路徑；本頁不提供 retry、discard、rebase 或 acknowledge。")
            if view is None:
                lines.append("Binding 尚未保存；目前工作配置尚未採用。")
            lines.append(f"Session：{'pending' if state.pending else 'idle'}；"
                         f"保留 Library draft：{'是' if state.library_draft else '否'}；"
                         f"reconciliation：{len(state.reconciliations)}")
        if view:
            persisted = view.persisted_binding
            persisted_text = (persisted.binding.selected_template_id or "—") if isinstance(persisted, LoadedNamingBinding) else "—"
            active = h.controller.naming_configuration
            lines += [f"已保存 Binding 選取：{persisted_text}；目前啟用："
                      + (active.binding.binding.selected_template_id if active else "尚未採用")]
            lines.append({SelectionPhase.SAVING: "正在保存 Binding；尚未採用。",
                SelectionPhase.RELOADING_LIBRARY: "正在重新載入 Library／Review；Binding 可能已保存。",
                SelectionPhase.READING_BINDING: "正在唯讀核對 Binding；不會重送保存。",
                SelectionPhase.REVIEW_READY: "Library 已重新核對；仍需獨立確認採用。",
                SelectionPhase.BLOCKED: "連接未完成；請核對來源或重新啟動，不會自動重試。",
                SelectionPhase.OBSOLETE: "流程已取消或過時；已保存的 Binding 不會撤銷。請重新啟動。",
                SelectionPhase.ACTIVATED: "共享命名配置已採用。"}[view.phase])
            if view.committed_save:
                lines.append("Binding 已確認 COMMITTED；即使稍後／取消，下次啟動仍可能啟用 Shared。")
            if view.token_changed:
                lines.append("Review 來源已與原 Preview 不同；請重新檢查全部內容並確認採用。")
            if view.failure:
                terminal = next((r for r in reversed(state.outcomes) if r.failure is view.failure), None)
                context = ("review" if terminal is not None and terminal.request.operation is Operation.LOAD
                    else "binding" if terminal is not None and terminal.request.resource is Resource.BINDING
                    and terminal.request.operation is Operation.SAVE else "connection")
                lines.append(_error_guidance(view.failure.code, context,
                    outcome=terminal.outcome if terminal else None))
            if view.unresolved:
                lines.append("有 UNKNOWN 未解決結果：保存可能已發生；核對不證明原 SAVE 已提交，不能採用。"
                    if any(r.result.outcome is Outcome.UNKNOWN for r in view.unresolved) else
                    "有未解決的來源衝突；不會覆寫，核對完成前不能採用。")
        elif preview:
            lines.append(f"候選路徑：{preview.path}")
            if state.pending is not None and state.pending.operation_id == preview.operation_id:
                lines.append("正在載入 Library…" if preview.phase != "obsolete" else "已要求取消，等待 LOAD terminal。")
            elif init is not None and init.phase in (InitializationPhase.INITIALIZING,
                    InitializationPhase.HANDOFF, InitializationPhase.BLOCKED, InitializationPhase.CREATED_INCOMPLETE):
                lines.append("舊 Preview 不授權新的建立或連接；請核對上方建立狀態。")
            elif preview.failure:
                lines.append("Library 讀取失敗：" + _error_guidance(preview.failure.code, "preview"))
            elif isinstance(preview.result.observation if preview.result else None, MissingNamingLibrary):
                lines.append("Library 不存在；請獨立確認建立。" if self._path_intent == "new"
                             else "Library 不存在；Existing 流程不會建立，請明確改用「建立新 Library…」。")
            elif self._catalog_available(preview):
                lines.append("Library Preview 已確認。請明確選擇範本，再保存連接。")
            elif self._path_intent == "new" and preview.loaded is not None:
                lines.append("目標已有 Library，不會覆寫；請明確改用「選擇既有 Library…」。")
            else:
                lines.append("Preview 已過時或取消；請重新選擇來源。")
        else:
            lines.append("選擇既有 Shared Library，或明確建立新 Library；不會自動匯入本機設定。")
        self.status_label.setText("\n".join(lines))
        self.browse_button.setEnabled(self._new_available() and view is None)
        self.new_button.setEnabled(self._new_available() and view is None)
        self.initialize_button.setEnabled(self._initialize_available())
        self.save_button.setEnabled(self._new_available() and self._catalog_available(preview)
            and selected is not None and view is None)
        self.reload_button.setEnabled(idle and view is not None
            and view.phase not in (SelectionPhase.OBSOLETE, SelectionPhase.ACTIVATED)
            and h.controller.busy_task is BusyTask.NONE)
        self.adopt_button.setEnabled(self._adopt_available(view))
        self.later_button.setEnabled(idle and view is not None and view.phase is SelectionPhase.REVIEW_READY)
        self.cancel_button.setEnabled(not self._confirming and (
            view is not None and view.phase not in (SelectionPhase.OBSOLETE, SelectionPhase.ACTIVATED)
            or view is None and self._initialization_owns_operation()
            and init is not None and (not init.cancelled or state.pending is not None)))
        self.close_button.setEnabled(not self._confirming)

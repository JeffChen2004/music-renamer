"""First connection UI; all persistence and activation belong to the Window Host."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)
from shiboken6 import isValid

from music_renamer_core.naming_library_store import MissingNamingLibrary, NamingLibraryStoreError
from .controller import BusyTask, NamingReadiness
from .naming_application import SelectionPhase
from .naming_binding import LoadedNamingBinding, MissingNamingBinding, NamingMode
from .naming_session import Outcome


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
        self.setWindowTitle("共享命名設定 — 連接既有 Library")
        self.resize(680, 560)
        self.browse_button = QPushButton("選擇既有 Library…")
        self.template_combo = QComboBox()
        self.template_combo.setPlaceholderText("請明確選擇範本（不使用預設選取）")
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.save_button = QPushButton("保存連接…")
        self.reload_button = QPushButton("重新核對來源")
        self.adopt_button = QPushButton("採用工作配置…")
        self.later_button = QPushButton("稍後採用")
        self.cancel_button = QPushButton("取消連接流程…")
        self.close_button = QPushButton("關閉")
        layout = QVBoxLayout(self)
        layout.addWidget(self.browse_button)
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
        return (self._alive() and not self._confirming and self.host.selection_owner_available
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
                h.connection_observation, self.template_combo.currentData())

    def _question(self, kind):
        text = {
            "binding": "保存連接後，這份 Shared Library 將成為下次啟動時的設定來源。"
                       "即使本次尚未完成採用，下次仍可能自動啟用 Shared。",
            "adoption": "採用後會替換目前工作中的 Template、Artist Aliases、Title Cleanup Rules；"
                        "Extraction 保持本機設定，原 Legacy settings 不會刪除或覆寫。",
            "cancel": "取消連接流程不會撤銷已保存的 Binding；下次啟動仍可能自動啟用 Shared。"
                      "取消後可能需要重新啟動，不能直接重試保存。",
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

    def _failure(self, error):
        if self._alive():
            self.refresh()
            self._error_state = self.host.session.state
            self.error_label.setText("操作未完成：" + getattr(error, "code", str(error))
                                    + "。請核對目前狀態；不會自動重送。")

    def _browse(self):
        if not self._new_available():
            return
        checkpoint = self._checkpoint()
        self._confirming = True
        self.refresh()
        try:
            path, _ = QFileDialog.getOpenFileName(self, "選擇既有 Shared Library", "", "JSON (*.json);;所有檔案 (*)")
            valid = self._alive() and self._checkpoint() == checkpoint
        finally:
            self._confirming = False
            if isValid(self) and not self._completed:
                self.refresh()
        if path and valid:
            self.preview_path(path)

    def preview_path(self, path):
        """The file picker and tests share the same guarded Host entry."""
        if not self._new_available():
            return
        try:
            self.host.request_candidate_preview(path)
        except (ValueError, RuntimeError, NamingLibraryStoreError) as error:
            self._failure(error)
        if self._alive():
            self.refresh()

    def _save(self):
        if not self._new_available():
            return
        preview, selected = self.host.candidate_preview, self.template_combo.currentData()
        if preview is None or not preview.eligible or selected is None:
            return
        if not self._confirmed("binding"):
            return
        current = self.host.candidate_preview
        if not self._new_available() or current != preview or self.template_combo.currentData() != selected:
            return
        try:
            self.host.request_library_connection(current.intent_id, selected)
        except (ValueError, RuntimeError) as error:
            self._failure(error)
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
            self._failure(error)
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
            self._failure(error)
        if self._alive():
            self.refresh()

    def _cancel(self):
        if not self._alive() or self._confirming:
            return
        view = self.host.connection_observation
        if view is None or view.phase in (SelectionPhase.ACTIVATED, SelectionPhase.OBSOLETE):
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
        if self.host.session.state.pending is not None:
            view = self.host.connection_observation
            if view is not None:
                self.host.cancel_library_connection(view.connection_id)
            else:
                self.host.cancel_candidate_preview()
            self.refresh()
            return  # Terminal delivery still owns the real outcome; close again afterwards.
        if self.host.connection_observation is None:
            self.host.cancel_candidate_preview()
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
        idle = state.pending is None and not self._confirming
        if self._error_state is not state:
            self.error_label.clear()
        loaded = view.review_library if view else preview.loaded if preview else None
        key = (("review", view.review_id) if view else
               ("preview", preview.intent_id, preview.result) if preview else None)
        if key != self._source_key:
            blocker = QSignalBlocker(self.template_combo)
            self.template_combo.clear()
            if loaded is not None:
                for definition in loaded.library.available_templates:
                    self.template_combo.addItem(f"{definition.display_name} — {definition.id}", definition.id)
            self.template_combo.setCurrentIndex(self.template_combo.findData(view.selected_id) if view else -1)
            self._source_key = key
            del blocker
        self.template_combo.setEnabled(self._new_available() and preview is not None and preview.eligible)
        selected = view.selected_id if view else self.template_combo.currentData()
        self.details.setPlainText(self._describe(loaded, selected) if loaded else "")
        lines = []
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
                lines.append(f"來源／操作錯誤：{view.failure.code}（{view.failure.operation}）")
            if view.unresolved:
                lines.append("有 stale／UNKNOWN 未解決結果：保存可能已發生；核對不證明原 SAVE 已提交，不能採用。")
        elif preview:
            lines.append(f"候選路徑：{preview.path}")
            if state.pending:
                lines.append("正在載入 Library…" if preview.phase != "obsolete" else "已要求取消，等待 LOAD terminal。")
            elif preview.failure:
                lines.append(f"Library 讀取失敗：{preview.failure.code}")
            elif isinstance(preview.result.observation if preview.result else None, MissingNamingLibrary):
                lines.append("Library 不存在；本版尚未提供建立功能。請選擇既有 Library。")
            elif preview.eligible:
                lines.append("Library Preview 已確認。請明確選擇範本，再保存連接。")
            else:
                lines.append("Preview 已過時或取消；請重新選擇來源。")
        else:
            lines.append("選擇既有 Shared Library；不會自動匯入本機設定或建立檔案。")
        self.status_label.setText("\n".join(lines))
        self.browse_button.setEnabled(self._new_available() and view is None)
        self.save_button.setEnabled(self._new_available() and preview is not None
            and preview.eligible and selected is not None and view is None)
        self.reload_button.setEnabled(idle and view is not None
            and view.phase not in (SelectionPhase.OBSOLETE, SelectionPhase.ACTIVATED)
            and h.controller.busy_task is BusyTask.NONE)
        self.adopt_button.setEnabled(self._adopt_available(view))
        self.later_button.setEnabled(idle and view is not None and view.phase is SelectionPhase.REVIEW_READY)
        self.cancel_button.setEnabled(not self._confirming and view is not None
            and view.phase not in (SelectionPhase.OBSOLETE, SelectionPhase.ACTIVATED))
        self.close_button.setEnabled(not self._confirming)

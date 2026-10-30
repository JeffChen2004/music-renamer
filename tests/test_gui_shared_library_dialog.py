"""First connection GUI, isolated from real APPDATA and all media operations."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QFileDialog
from shiboken6 import delete
from music_renamer_core import TitleCleanupRule, TitleCleanupRuleKind

from music_renamer_core.naming_library_store import MissingNamingLibrary, NamingLibraryStore
from music_renamer_gui.controller import ApplicationController, NamingReadiness, BusyTask
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.shared_library_dialog import SharedLibraryDialog
from music_renamer_gui.naming_application import SelectionPhase
from music_renamer_gui.naming_binding import MissingNamingBinding, NamingBindingStore
from music_renamer_gui.naming_session import Operation, Outcome
from music_renamer_gui.settings import ExtractionRuleConfig
from test_gui_naming_connection import Runner, isolation
from test_gui_naming_selection import sources, seed_plan_and_undo


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    w = MainWindow(ApplicationController(extraction_rules=ExtractionRuleConfig(True, False)))
    w.controller.set_template_text("working {title}")
    r = Runner()
    qtbot.addWidget(w)
    w.show()
    w.start_naming_startup(binding_path=tmp_path / "binding.json", runner=r)
    r.finish(MissingNamingBinding(w.naming_host.session.binding_path))
    shared = sources(tmp_path)[1]
    shared = replace(shared, library=replace(shared.library, title_cleanup_rules=(
        TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, " 前奏 "),)))
    # pytest-qt closes registered widgets before fixture finalizers. Supply
    # explicit test-only exit consent before yield, not after that close hook.
    monkeypatch.setattr(w, "_confirm_unresolved_exit", lambda: True)
    yield w, r, shared
    if w.naming_host.session.state.pending:
        r.finish(code="cancelled_read" if w.naming_host.session.state.pending.operation is Operation.LOAD
                 else "cancelled_before_commit")
    if w.shared_library_dialog is not None:
        w.shared_library_dialog.reject()
    monkeypatch.setattr(w, "_confirm_unresolved_exit", lambda: True)
    w.close()


def open_dialog(data, monkeypatch):
    w, r, shared = data
    w.shared_library_button.click()
    d = w.shared_library_dialog
    assert d is not None and d.isVisible()
    monkeypatch.setattr(d, "_question", lambda kind: True)
    return d


def preview(data, monkeypatch):
    d = open_dialog(data, monkeypatch)
    w, r, shared = data
    d.preview_path(shared.token.path)
    assert "正在載入" in d.status_label.text() and not d.save_button.isEnabled()
    r.finish(shared)
    return d


def connect(data, monkeypatch):
    d = preview(data, monkeypatch)
    d.template_combo.setCurrentIndex(d.template_combo.findData("custom.two"))
    d.save_button.click()
    return d


def review(data, monkeypatch, *, changed=False):
    d = connect(data, monkeypatch)
    w, r, shared = data
    committed = r.finish()
    observed = replace(shared, token=replace(shared.token, sha256="f" * 64)) if changed else shared
    result = r.finish(observed)
    assert "已重新核對" in d.status_label.text()
    assert w.naming_host.connection_observation.committed_save is committed
    assert w.naming_host.connection_observation.review_result is result
    return d


def test_single_windowmodal_entry_and_no_default_selection(window, monkeypatch):
    w, r, shared = window
    d = preview(window, monkeypatch)
    assert d.windowModality() is Qt.WindowModality.WindowModal
    assert d.template_combo.currentIndex() == -1
    assert d.template_combo.findData("builtin.music-renamer") >= 0
    assert d.template_combo.findData("custom.two") >= 0
    assert not d.save_button.isEnabled() and "明確選擇" in d.status_label.text()
    w._shared_library_requested()
    assert w.shared_library_dialog is d and len(r.calls) == 2
    d.template_combo.setCurrentIndex(d.template_combo.findData("custom.two"))
    assert d.save_button.isEnabled() and "custom.two" in d.details.toPlainText()
    assert shared.library.resolve_template("custom.two").template in d.details.toPlainText()
    assert "Raw" in d.details.toPlainText()
    assert w.controller.template_text == "working {title}"


def test_real_file_picker_route(window, monkeypatch):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(shared.token.path), "JSON"))
    d.browse_button.click()
    assert r.calls[-1][0].operation is Operation.LOAD and r.calls[-1][0].path == shared.token.path
    r.finish(shared)
    assert "Preview 已確認" in d.status_label.text()


@pytest.mark.parametrize("kind", ["binding", "adoption", "cancel"])
def test_confirmation_declined_has_no_mutation(window, monkeypatch, kind):
    w, r, shared = window
    d = preview(window, monkeypatch) if kind == "binding" else review(window, monkeypatch)
    d.template_combo.setCurrentIndex(d.template_combo.findData("custom.two"))
    monkeypatch.setattr(d, "_question", lambda _: False)
    state, before, calls = w.naming_host.session.state, dict(vars(w.controller)), len(r.calls)
    {"binding": d.save_button, "adoption": d.adopt_button, "cancel": d.cancel_button}[kind].click()
    assert w.naming_host.session.state is state and vars(w.controller) == before and len(r.calls) == calls
    assert not d.close_in_progress


def test_binding_save_review_adoption_are_separate_and_preserve_undo(window, monkeypatch, tmp_path):
    w, r, shared = window
    plan, execution = seed_plan_and_undo(w.controller, tmp_path)
    extraction, undo = w.controller.extraction_rules, w.controller.undo_executor
    d = connect(window, monkeypatch)
    assert "正在保存 Binding" in d.status_label.text() and not d.save_button.isEnabled()
    assert not w.controller.naming_ready and w.controller.active_plan is None
    calls = len(r.calls)
    d._save()
    assert len(r.calls) == calls
    r.finish()
    assert "重新載入" in d.status_label.text() and not d.adopt_button.isEnabled()
    r.finish(shared)
    assert w.controller.naming_configuration is None and d.adopt_button.isEnabled()
    assert "尚未採用" in d.status_label.text()
    d.adopt_button.click()
    assert w.shared_library_dialog is None and w.controller.naming_readiness is NamingReadiness.SHARED_READY
    assert w.controller.template_text == shared.library.resolve_template("custom.two").template
    assert w.controller.artist_alias_rules == shared.library.artist_aliases
    assert w.controller.title_cleanup_rules == shared.library.title_cleanup_rules
    assert w.controller.undoable_execution is execution and w.controller.undo_executor is undo
    assert w.controller.extraction_rules == extraction
    assert w.template_selector.currentData() == "custom.two" and w.manager_button.isEnabled()
    assert not w.shared_library_button.isEnabled()


def test_later_reopens_same_review_without_io(window, monkeypatch):
    w, r, _ = window
    d = review(window, monkeypatch)
    view, state, calls = w.naming_host.connection_observation, w.naming_host.session.state, len(r.calls)
    d.later_button.click()
    assert w.shared_library_dialog is None and w.shared_library_button.isEnabled()
    assert not w.template_edit.isEnabled() and not w.controller.naming_ready
    d2 = open_dialog(window, monkeypatch)
    assert w.naming_host.connection_observation.review_id == view.review_id and w.naming_host.session.state is state
    assert d2.adopt_button.isEnabled() and len(r.calls) == calls
    d2.adopt_button.click()
    assert w.controller.naming_readiness is NamingReadiness.SHARED_READY


def test_explicit_cancel_does_not_undo_committed_binding(window, monkeypatch):
    w, r, _ = window
    d = review(window, monkeypatch)
    saved = w.naming_host.session.state.binding
    d.cancel_button.click()
    assert w.naming_host.session.state.binding is saved and not w.controller.naming_ready
    assert "不會撤銷" in d.status_label.text() and "重新啟動" in d.status_label.text()
    assert not d.adopt_button.isEnabled() and not d.browse_button.isEnabled()


@pytest.mark.parametrize("stage", ["preview", "save", "review"])
@pytest.mark.parametrize("owner", ["dialog", "window"])
def test_pending_close_retains_real_terminal(window, monkeypatch, stage, owner):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    d.preview_path(shared.token.path)
    if stage != "preview":
        r.finish(shared)
        d.template_combo.setCurrentIndex(d.template_combo.findData("custom.two"))
        d.save_button.click()
        if stage == "review":
            r.finish()
    request = w.naming_host.session.state.pending
    assert not (d.close() if owner == "dialog" else w.close())
    assert w.shared_library_dialog is d and w.naming_host.session.state.pending is request
    assert w.naming_host.session.state.cancellation_requested
    terminal = r.finish() if stage == "save" else r.finish(shared)
    assert w.naming_host.session.state.outcomes[-1] is terminal
    assert w.naming_host.session.state.pending is None and w.controller.naming_configuration is None
    if stage == "save":
        assert w.naming_host.connection_observation.committed_save is terminal
        assert "COMMITTED" in d.status_label.text()
    d.reject()
    assert w.shared_library_dialog is None


@pytest.mark.parametrize("failure,outcome", [("io_error", Outcome.NOT_COMMITTED),
    ("stale_binding", Outcome.NOT_COMMITTED), ("already_exists", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_save_failure_visible_no_retry(window, monkeypatch, failure, outcome):
    w, r, _ = window
    d = connect(window, monkeypatch)
    calls = len(r.calls)
    result = r.finish(code=failure, outcome=outcome)
    assert failure in d.status_label.text() and not d.adopt_button.isEnabled()
    assert not d.save_button.isEnabled() and len(r.calls) == calls
    assert w.naming_host.session.state.outcomes[-1] is result
    if outcome is Outcome.UNKNOWN:
        assert "可能已發生" in d.status_label.text()


@pytest.mark.parametrize("kind", ["missing", "corrupt", "unsupported"])
def test_invalid_library_no_initialize(window, monkeypatch, kind):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    d.preview_path(shared.token.path)
    if kind == "missing":
        r.finish(MissingNamingLibrary(shared.token.path))
        assert "Existing 流程不會建立" in d.status_label.text()
    else:
        code = "invalid_document" if kind == "corrupt" else "unsupported_schema"
        r.finish(code=code)
        assert code in d.status_label.text()
    assert not d.save_button.isEnabled() and d.browse_button.isEnabled()
    assert all(call[0].operation is Operation.LOAD for call in r.calls)


def test_token_changed_and_failed_review_are_distinct(window, monkeypatch):
    w, r, _ = window
    d = review(window, monkeypatch, changed=True)
    assert "原 Preview 不同" in d.status_label.text()
    d.reload_button.click()
    r.finish(w.naming_host.session.state.binding)
    r.finish(code="permission_denied")
    assert "COMMITTED" in d.status_label.text() and "permission_denied" in d.status_label.text()
    assert not d.adopt_button.isEnabled() and w.controller.naming_configuration is None


@pytest.mark.parametrize("action", ["close", "input", "nested"])
@pytest.mark.parametrize("kind", ["binding", "adoption"])
def test_real_modal_reentrancy_never_authorizes_old_confirmation(window, monkeypatch, action, kind):
    w, r, _ = window
    d = preview(window, monkeypatch) if kind == "binding" else review(window, monkeypatch)
    d.template_combo.setCurrentIndex(d.template_combo.findData("custom.two"))
    monkeypatch.setattr(d, "_question", SharedLibraryDialog._question.__get__(d))
    assert (d.save_button if kind == "binding" else d.adopt_button).isEnabled()
    before, calls = dict(vars(w.controller)), len(r.calls)
    observed = []
    def during_modal():
        box = QApplication.activeModalWidget()
        observed.append(isinstance(box, QMessageBox))
        if action == "close":
            observed.append(not w.close())
        elif action == "input":
            w.controller.set_template_text("newer {title}")
        else:
            d.reject()  # Invalidates the attempt without nested prompts/discard.
        box.button(QMessageBox.StandardButton.Yes).click()
    QTimer.singleShot(0, during_modal)
    (d.save_button if kind == "binding" else d.adopt_button).click()
    assert observed and all(observed) and len(r.calls) == calls
    if action != "input":
        assert vars(w.controller) == before
    else:
        assert w.controller.template_text == "newer {title}"
    assert w.shared_library_dialog is d and not d.close_in_progress


def test_forced_destruction_preserves_host_delivery_and_reopen(window, monkeypatch):
    w, r, shared = window
    d = connect(window, monkeypatch)
    h = w.naming_host
    delete(d)
    assert w.shared_library_dialog is None
    saved = r.finish()
    r.finish(shared)
    assert h.connection_observation.committed_save is saved and h.connection_observation.review_library is shared
    reopened = open_dialog(window, monkeypatch)
    assert reopened.adopt_button.isEnabled() and "尚未採用" in reopened.status_label.text()


def test_handlers_block_media_and_configuration_without_erasing_undo(window, monkeypatch, tmp_path):
    w, r, _ = window
    _, execution = seed_plan_and_undo(w.controller, tmp_path)
    d = open_dialog(window, monkeypatch)
    before = dict(vars(w.controller))
    for action in (w._browse_folder, w._preview_requested, w._rename_requested, w._undo_requested,
                   w._artist_aliases_requested, w._title_cleanup_requested, w._extraction_requested,
                   lambda: w._template_changed("not allowed {title}")):
        action()
    assert vars(w.controller) == before and w.controller.undoable_execution is execution
    assert not w.scan_button.isEnabled() and not w.format_editor.template_edit.isEnabled()
    assert not w.undo_button.isEnabled() and not w.manager_button.isEnabled()
    d.reject()
    assert w.undo_button.isEnabled()


@pytest.mark.parametrize("readiness", [NamingReadiness.PENDING, NamingReadiness.BLOCKED])
def test_startup_not_ready_does_not_open(window, readiness):
    w, r, _ = window
    w.controller.set_naming_readiness(readiness)
    w.render_state()
    w._shared_library_requested()
    assert not w.shared_library_button.isEnabled() and w.shared_library_dialog is None


@pytest.mark.parametrize("busy", list(BusyTask)[1:])
def test_media_busy_does_not_open(window, busy):
    w, _, _ = window
    w.controller.busy_task = busy
    try:
        w.render_state()
        w._shared_library_requested()
        assert w.shared_library_dialog is None and not w.shared_library_button.isEnabled()
    finally:
        w.controller.busy_task = BusyTask.NONE


@pytest.mark.parametrize("action", ["later", "adopt"])
def test_native_gui_connection_restart(qtbot, tmp_path, monkeypatch, action):
    from music_renamer_gui.settings import ApplicationSettingsStore
    shared = sources(tmp_path)[1]
    NamingLibraryStore(shared.token.path).initialize(shared.library)
    local = tmp_path / "local.json"
    from music_renamer_gui.settings import ApplicationSettings
    ApplicationSettingsStore(local).save(ApplicationSettings())
    raw = shared.token.path.read_bytes(), local.read_bytes()
    w = MainWindow(ApplicationController())
    qtbot.addWidget(w)
    w.start_naming_startup(binding_path=tmp_path / "binding.json")
    qtbot.waitUntil(lambda: w.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    w._shared_library_requested()
    d = w.shared_library_dialog
    monkeypatch.setattr(d, "_question", lambda _: True)
    d.preview_path(shared.token.path)
    qtbot.waitUntil(lambda: w.naming_host.session.state.pending is None)
    d.template_combo.setCurrentIndex(d.template_combo.findData("custom.two"))
    d.save_button.click()
    qtbot.waitUntil(lambda: w.naming_host.session.state.pending is None)
    assert d.adopt_button.isEnabled()
    binding = NamingBindingStore(w.naming_host.session.binding_path).load()
    assert binding.binding.selected_template_id == "custom.two"
    (d.later_button if action == "later" else d.adopt_button).click()
    assert (w.controller.naming_configuration is not None) == (action == "adopt")
    assert w.close()
    restarted = MainWindow(ApplicationController())
    qtbot.addWidget(restarted)
    restarted.start_naming_startup(binding_path=binding.token.path)
    qtbot.waitUntil(lambda: restarted.controller.naming_readiness is not NamingReadiness.PENDING)
    assert restarted.controller.naming_readiness is NamingReadiness.SHARED_READY
    assert restarted.template_selector.currentData() == "custom.two"
    assert (shared.token.path.read_bytes(), local.read_bytes()) == raw
    assert restarted.close()


def test_confirmation_exception_restores_controls_without_mutation(window, monkeypatch):
    w, r, _ = window
    d = preview(window, monkeypatch)
    d.template_combo.setCurrentIndex(d.template_combo.findData("custom.two"))
    state, calls, before = w.naming_host.session.state, len(r.calls), dict(vars(w.controller))
    def fail(_):
        raise RuntimeError("controlled confirmation failure")
    monkeypatch.setattr(d, "_question", fail)
    with pytest.raises(RuntimeError, match="controlled confirmation failure"):
        d._save()
    assert not d.close_in_progress and d.save_button.isEnabled() and d.close_button.isEnabled()
    assert w.naming_host.session.state is state and len(r.calls) == calls and vars(w.controller) == before


def test_invalid_path_visible_without_submission(window, monkeypatch):
    w, r, _ = window
    d = open_dialog(window, monkeypatch)
    calls = len(r.calls)
    d.preview_path("relative.json")
    assert "unsupported_path" in d.error_label.text() and len(r.calls) == calls


def test_selected_id_removed_blocks_adoption_without_default(window, monkeypatch):
    w, r, shared = window
    d = connect(window, monkeypatch)
    r.finish()
    changed = replace(shared, library=shared.library.delete_template("custom.two"))
    r.finish(changed)
    assert w.naming_host.connection_observation.phase is SelectionPhase.BLOCKED
    assert "COMMITTED" in d.status_label.text() and not d.adopt_button.isEnabled()
    assert w.controller.naming_configuration is None


def test_nested_duplicate_save_during_confirmation_is_ignored(window, monkeypatch):
    w, r, _ = window
    d = preview(window, monkeypatch)
    d.template_combo.setCurrentIndex(d.template_combo.findData("custom.two"))
    questions = []
    def question(kind):
        questions.append(kind)
        d._save()
        w._shared_library_requested()
        return True
    monkeypatch.setattr(d, "_question", question)
    d.save_button.click()
    assert questions == ["binding"] and w.shared_library_dialog is d
    assert sum(call[0].operation is Operation.SAVE for call in r.calls) == 1


def test_unknown_readback_never_enables_first_adoption(window, monkeypatch):
    from music_renamer_gui.naming_binding import LoadedNamingBinding, BindingToken
    w, r, shared = window
    d = connect(window, monkeypatch)
    request = w.naming_host.session.state.pending
    r.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    d.reload_button.click()
    observed = LoadedNamingBinding(request.candidate, BindingToken(request.path, "c" * 64))
    r.finish(observed)
    r.finish(shared)
    assert w.naming_host.connection_observation.review_library is shared
    assert "UNKNOWN" in d.status_label.text() and not d.adopt_button.isEnabled()
    assert w.controller.naming_configuration is None


def test_idle_window_close_closes_dialog_and_seals_existing_host(window, monkeypatch):
    w, r, _ = window
    d = preview(window, monkeypatch)
    calls = len(r.calls)
    assert w.close()
    assert w.shared_library_dialog is None and w._exit_accepted and len(r.calls) == calls
    assert not w.naming_host.selection_owner_available


def test_accepted_unknown_exit_does_not_prompt_again(window, monkeypatch):
    w, r, _ = window
    d = connect(window, monkeypatch)
    r.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    asked = []
    def consent():
        asked.append(True)
        return True
    monkeypatch.setattr(w, "_confirm_unresolved_exit", consent)
    assert w.close() and w.shared_library_dialog is None
    assert w.close() and asked == [True]

"""Creation UI using real Window/Host/Session, with no media or real APPDATA."""

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from shiboken6 import delete

from music_renamer_core.naming_library import NamingLibrary
from music_renamer_core.naming_library_store import MissingNamingLibrary, NamingLibraryStore
from music_renamer_gui.controller import ApplicationController, NamingReadiness
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_application import InitializationPhase
from music_renamer_gui.naming_binding import NamingBindingStore
from music_renamer_gui.naming_session import Operation, Outcome
from music_renamer_gui.shared_library_dialog import SharedLibraryDialog
from test_gui_shared_library_dialog import window, open_dialog
from test_gui_naming_connection import isolation
from test_gui_naming_initialization import committed
from test_gui_naming_selection import seed_plan_and_undo


def missing(data, monkeypatch):
    w, r, shared = data
    d = open_dialog(data, monkeypatch)
    d.preview_path(shared.token.path, new=True)
    r.finish(MissingNamingLibrary(shared.token.path))
    assert d.initialize_button.isEnabled() and "獨立確認建立" in d.status_label.text()
    return d


def creating(data, monkeypatch):
    d = missing(data, monkeypatch)
    d.initialize_button.click()
    assert data[0].naming_host.session.state.pending.operation is Operation.INITIALIZE
    return d


def fresh(data, monkeypatch):
    d = creating(data, monkeypatch)
    w, r, shared = data
    r.finish(committed(shared.token.path))
    r.finish(committed(shared.token.path))
    return d


def test_new_picker_and_missing_preview_no_write(window, monkeypatch):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    calls = []
    def picker(*args, **kwargs):
        calls.append(kwargs)
        assert not d.new_button.isEnabled()
        return str(shared.token.path), "JSON"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    state, before = w.naming_host.session.state, dict(vars(w.controller))
    d.new_button.click()
    assert calls[0]["options"] & QFileDialog.Option.DontConfirmOverwrite
    assert r.calls[-1][0].operation is Operation.LOAD
    assert not d.new_button.isEnabled() and not d.initialize_button.isEnabled()
    r.finish(MissingNamingLibrary(shared.token.path))
    assert d.initialize_button.isEnabled() and d.template_combo.count() == 0
    assert w.naming_host.session.state.binding is state.binding
    assert vars(w.controller) == before and not shared.token.path.exists()
    assert all(call[0].operation is Operation.LOAD for call in r.calls)


@pytest.mark.parametrize("kind", ["existing", "corrupt", "unsupported"])
def test_new_existing_or_invalid_never_overwrites(window, monkeypatch, kind):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    d.preview_path(shared.token.path, new=True)
    if kind == "existing":
        r.finish(shared)
        assert "已有 Library" in d.status_label.text()
    else:
        r.finish(code="invalid_document" if kind == "corrupt" else "unsupported_schema")
        assert "讀取失敗" in d.status_label.text()
    calls, state = len(r.calls), w.naming_host.session.state
    d._initialize()
    d._save()
    assert len(r.calls) == calls and w.naming_host.session.state is state
    assert not d.initialize_button.isEnabled() and not d.save_button.isEnabled()
    assert d.template_combo.count() == 0


def test_switch_intent_requires_new_load_and_uuid(window, monkeypatch):
    w, r, shared = window
    d = missing(window, monkeypatch)
    original = w.naming_host.candidate_preview
    d.preview_path(shared.token.path)
    r.finish(MissingNamingLibrary(shared.token.path))
    assert not d.initialize_button.isEnabled()
    assert w.naming_host.candidate_preview.intent_id != original.intent_id
    d.preview_path(shared.token.path, new=True)
    r.finish(MissingNamingLibrary(shared.token.path))
    assert d.initialize_button.isEnabled()
    assert w.naming_host.candidate_preview.intent_id != original.intent_id


@pytest.mark.parametrize("existing_to_new", [True, False])
def test_failed_path_admission_preserves_source_authorization(window, monkeypatch, existing_to_new):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    d.preview_path(shared.token.path, new=not existing_to_new)
    r.finish(MissingNamingLibrary(shared.token.path) if existing_to_new else shared)
    original = w.naming_host.candidate_preview
    state, before, calls = w.naming_host.session.state, dict(vars(w.controller)), len(r.calls)
    picker = "getSaveFileName" if existing_to_new else "getOpenFileName"
    monkeypatch.setattr(QFileDialog, picker,
        lambda *args, **kwargs: (r"\\server\share\rejected-library.json", "JSON"))
    (d.new_button if existing_to_new else d.browse_button).click()
    assert w.naming_host.candidate_preview.intent_id == original.intent_id
    assert w.naming_host.candidate_preview.result is original.result
    assert not d.initialize_button.isEnabled()
    assert not d.save_button.isEnabled() and not d.template_combo.isEnabled()
    assert d.template_combo.count() == 0
    d._initialize()
    d._save()
    assert w.naming_host.session.state is state and vars(w.controller) == before
    assert len(r.calls) == calls
    assert not w.naming_host.session.binding_path.exists()


@pytest.mark.parametrize("new", [False, True])
def test_path_intent_waits_for_return_during_synchronous_changed(window, monkeypatch, new):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    observed = []
    submit = r.submit
    def immediate(request, cancellation, callback):
        submit(request, cancellation, callback)
        r.finish(MissingNamingLibrary(shared.token.path) if new else shared)
    monkeypatch.setattr(r, "submit", immediate)
    def changed():
        observed.append((d.initialize_button.isEnabled(), d.save_button.isEnabled(),
                         d.template_combo.isEnabled(), len(r.calls)))
        d._initialize()
        d._save()
        d.preview_path(shared.token.path, new=not new)
        assert len(r.calls) == observed[-1][-1]
    w.naming_host.changed.connect(changed)
    d.preview_path(shared.token.path, new=new)
    assert observed and all(not any(row[:3]) for row in observed)
    assert len(r.calls) == 2  # Startup + the one admitted Candidate LOAD.
    preview = w.naming_host.candidate_preview
    assert preview.result is w.naming_host.session.state.outcomes[-1]
    assert d.initialize_button.isEnabled() == new
    assert d.template_combo.isEnabled() == (not new)
    assert all(call[0].operation is Operation.LOAD for call in r.calls)


@pytest.mark.parametrize("new", [False, True])
def test_same_path_new_uuid_cannot_inherit_dialog_path_intent(window, monkeypatch, new):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    observation = MissingNamingLibrary(shared.token.path) if new else shared
    d.preview_path(shared.token.path, new=new)
    r.finish(observation)
    original = w.naming_host.candidate_preview
    # A different public Host request is not the Dialog's path intent, even at A again.
    identity = w.naming_host.request_candidate_preview(shared.token.path)
    r.finish(observation)
    current = w.naming_host.candidate_preview
    assert current.intent_id == identity and current.intent_id != original.intent_id
    assert current.path == original.path and current.result is not original.result
    state, calls = w.naming_host.session.state, len(r.calls)
    assert not d.initialize_button.isEnabled() and not d.template_combo.isEnabled()
    d._initialize()
    d._save()
    assert w.naming_host.session.state is state and len(r.calls) == calls
    # A fresh request from the actual Dialog restores its own legitimate source.
    d.preview_path(shared.token.path, new=new)
    r.finish(observation)
    assert d.initialize_button.isEnabled() == new
    assert d.template_combo.isEnabled() == (not new)


def test_reentrant_host_replacement_before_path_return_does_not_gain_intent(window, monkeypatch):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    submit = r.submit
    identities = []
    def immediate(request, cancellation, callback):
        submit(request, cancellation, callback)
        r.finish(MissingNamingLibrary(shared.token.path))
    monkeypatch.setattr(r, "submit", immediate)
    def changed():
        preview = w.naming_host.candidate_preview
        if preview is not None and preview.phase == "ready" and not identities and w.naming_host.selection_owner_available:
            identities.append(preview.intent_id)
            w.naming_host.request_candidate_preview(shared.token.path)
    w.naming_host.changed.connect(changed)
    d.preview_path(shared.token.path, new=True)
    current = w.naming_host.candidate_preview
    assert identities and current.intent_id != identities[0]
    assert current.path == shared.token.path and current.phase == "ready"
    calls = len(r.calls)
    assert not d.initialize_button.isEnabled()
    d._initialize()
    assert len(r.calls) == calls and w.naming_host.initialization_observation is None


@pytest.mark.parametrize("change", ["controller", "session"])
def test_same_preview_cannot_inherit_new_generation(window, monkeypatch, change):
    w, r, shared = window
    d = missing(window, monkeypatch)
    original = w.naming_host.candidate_preview
    if change == "controller":
        w.controller.set_template_text("new generation {title}")
    else:
        from music_renamer_gui.naming_session import Resource
        w.naming_host.session.set_library_draft(NamingLibrary())
        w.naming_host.session.discard_draft(Resource.LIBRARY)
    d.refresh()
    assert w.naming_host.candidate_preview.intent_id == original.intent_id
    assert w.naming_host.candidate_preview.path == original.path
    state, calls = w.naming_host.session.state, len(r.calls)
    assert not d.initialize_button.isEnabled()
    d._initialize()
    assert w.naming_host.session.state is state and len(r.calls) == calls
    assert w.naming_host.initialization_observation is None


def test_path_return_does_not_capture_new_session_generation_for_old_load(window, monkeypatch):
    from music_renamer_gui.naming_session import Resource
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    submit = r.submit
    advanced = []
    def immediate(request, cancellation, callback):
        submit(request, cancellation, callback)
        r.finish(MissingNamingLibrary(shared.token.path))
    monkeypatch.setattr(r, "submit", immediate)
    def changed():
        preview = w.naming_host.candidate_preview
        if preview is not None and preview.phase == "ready" and not advanced and w.naming_host.selection_owner_available:
            advanced.append(True)
            w.naming_host.session.set_library_draft(NamingLibrary())
            w.naming_host.session.discard_draft(Resource.LIBRARY)
    w.naming_host.changed.connect(changed)
    d.preview_path(shared.token.path, new=True)
    assert advanced and w.naming_host.session.state.library_draft is None
    assert not d.initialize_button.isEnabled()
    calls = len(r.calls)
    d._initialize()
    assert len(r.calls) == calls and w.naming_host.initialization_observation is None


@pytest.mark.parametrize("action", ["input", "close", "exception"])
def test_path_request_changed_invalidation_or_exception_fails_closed(window, monkeypatch, action):
    w, r, shared = window
    d = open_dialog(window, monkeypatch)
    changed_once = []
    def changed():
        if not changed_once:
            changed_once.append(True)
            if action == "input":
                w.controller.set_template_text("newer {title}")
            elif action == "close":
                d.reject()
    w.naming_host.changed.connect(changed)
    if action == "exception":
        original = w.naming_host.request_candidate_preview
        def fail(path):
            original(path)
            raise RuntimeError("controlled post-admission error")
        monkeypatch.setattr(w.naming_host, "request_candidate_preview", fail)
    d.preview_path(shared.token.path, new=True)
    if w.naming_host.session.state.pending:
        r.finish(MissingNamingLibrary(shared.token.path))
    calls = len(r.calls)
    if action == "close":
        assert w.shared_library_dialog is None
    else:
        assert not d.initialize_button.isEnabled() and not d.save_button.isEnabled()
        d._initialize()
        d._save()
    assert len(r.calls) == calls and w.naming_host.initialization_observation is None
    assert all(call[0].operation is Operation.LOAD for call in r.calls)


@pytest.mark.parametrize("answer", [False, 1, "True"])
def test_decline_initialize_zero_mutation(window, monkeypatch, answer):
    w, r, _ = window
    d = missing(window, monkeypatch)
    monkeypatch.setattr(d, "_question", lambda _: answer)
    state, before, calls = w.naming_host.session.state, dict(vars(w.controller)), len(r.calls)
    d.initialize_button.click()
    assert w.naming_host.session.state is state and vars(w.controller) == before and len(r.calls) == calls
    assert w.naming_host.initialization_observation is None


def test_initialize_handoff_catalog_and_no_implicit_connection(window, monkeypatch):
    w, r, shared = window
    d = missing(window, monkeypatch)
    old, before = w.naming_host.candidate_preview, dict(vars(w.controller))
    d.initialize_button.click()
    assert r.calls[-1][0].candidate == NamingLibrary()
    assert "INITIALIZE" in d.status_label.text()
    calls = len(r.calls)
    d._initialize()
    d._browse_new()
    assert len(r.calls) == calls
    created = r.finish(committed(shared.token.path))
    assert "COMMITTED" in d.status_label.text() and "新的 Candidate" in d.status_label.text()
    assert w.naming_host.candidate_preview.intent_id != old.intent_id
    assert not d.save_button.isEnabled()
    # The child LOAD, not the seed, supplies current content (external update).
    r.finish(shared)
    assert d.template_combo.findData("custom.two") >= 0 and d.template_combo.currentIndex() == -1
    assert "Binding 尚未保存" in d.status_label.text()
    assert w.naming_host.initialization_observation.result is created
    assert w.naming_host.initialization_observation.candidate_id == w.naming_host.candidate_preview.intent_id
    assert vars(w.controller) == before
    assert all(x[0].operation is not Operation.SAVE for x in r.calls)


@pytest.mark.parametrize("action", ["close", "input", "nested", "preview", "exception"])
def test_initialize_real_modal_checkpoint(window, monkeypatch, action):
    w, r, shared = window
    d = missing(window, monkeypatch)
    calls = len(r.calls)
    monkeypatch.setattr(d, "_question", SharedLibraryDialog._question.__get__(d))
    def during_modal():
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox)
        if action == "close":
            assert not w.close()
        elif action == "input":
            w.controller.set_template_text("new {title}")
        elif action == "nested":
            d._initialize()
            d.reject()
        elif action == "preview":
            w.naming_host.request_candidate_preview(shared.token.path)
            r.finish(MissingNamingLibrary(shared.token.path))
        box.button(QMessageBox.StandardButton.Yes).click()
    if action == "exception":
        def fail(_):
            raise RuntimeError("question failed")
        monkeypatch.setattr(d, "_question", fail)
        with pytest.raises(RuntimeError, match="question failed"):
            d._initialize()
    else:
        QTimer.singleShot(0, during_modal)
        d.initialize_button.click()
    assert not d.close_in_progress and d.close_button.isEnabled()
    assert not any(call[0].operation is Operation.INITIALIZE for call in r.calls)
    assert len(r.calls) == calls + (action == "preview")


@pytest.mark.parametrize("code,outcome", [("permission_denied", Outcome.NOT_COMMITTED),
    ("already_exists", Outcome.NOT_COMMITTED), ("io_error", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_failed_initialize_reopen_is_status_only(window, monkeypatch, code, outcome):
    w, r, _ = window
    d = creating(window, monkeypatch)
    result = r.finish(code=code, outcome=outcome)
    state, calls = w.naming_host.session.state, len(r.calls)
    assert code in d.status_label.text() and outcome.value.upper() in d.status_label.text()
    assert "重新啟動" in d.status_label.text()
    assert state.library_draft is not None and w.controller.naming_ready
    d.reject()
    assert w.shared_library_button.isEnabled() and w.template_edit.isEnabled()
    reopened = open_dialog(window, monkeypatch)
    assert code in reopened.status_label.text()
    assert not reopened.new_button.isEnabled() and not reopened.initialize_button.isEnabled()
    reopened._initialize()
    assert w.naming_host.session.state is state and len(r.calls) == calls
    assert w.naming_host.initialization_observation.result is result


@pytest.mark.parametrize("stage", ["initialize", "child"])
@pytest.mark.parametrize("owner", ["dialog", "window", "button"])
def test_pending_cancel_routes_to_initialize_retains_outcome(window, monkeypatch, stage, owner):
    w, r, shared = window
    d = creating(window, monkeypatch)
    if stage == "child":
        r.finish(committed(shared.token.path))
    pending, calls = w.naming_host.session.state.pending, len(r.calls)
    if owner == "button":
        d.cancel_button.click()
    else:
        assert not (d.close() if owner == "dialog" else w.close())
    assert w.naming_host.session.state.cancellation_requested
    if owner != "window":
        assert w.naming_host.initialization_observation.cancelled
    # Window Close uses the existing all-owner coordinator's Session cancellation;
    # the terminal handler consumes that flag before accept_result clears it.
    assert w.naming_host.session.state.pending is pending
    terminal = r.finish(committed(shared.token.path))
    assert w.naming_host.session.state.outcomes[-1] is terminal
    assert len(r.calls) == calls and w.controller.naming_configuration is None
    assert "COMMITTED" in d.status_label.text()
    d.reject()
    assert w.shared_library_dialog is None


def test_close_during_host_admission_prevents_submission(window, monkeypatch):
    w, r, _ = window
    d = missing(window, monkeypatch)
    events = []
    def changed():
        init = w.naming_host.initialization_observation
        if init is not None and init.request is None and not events:
            events.append(True)
            assert not d.close()
    w.naming_host.changed.connect(changed)
    calls, before = len(r.calls), dict(vars(w.controller))
    d.initialize_button.click()
    assert events and len(r.calls) == calls and vars(w.controller) == before
    assert w.naming_host.initialization_observation.cancelled
    assert not w.naming_host.close_preflight().admitting
    assert not d.initialize_button.isEnabled() and not d.new_button.isEnabled()


@pytest.mark.parametrize("stage", ["initialize", "child"])
def test_forced_destroy_retains_terminal_and_reopens(window, monkeypatch, stage):
    w, r, shared = window
    d = creating(window, monkeypatch)
    if stage == "child":
        r.finish(committed(shared.token.path))
    delete(d)
    assert w.shared_library_dialog is None
    r.finish(committed(shared.token.path))
    if stage == "initialize":
        r.finish(committed(shared.token.path))
    d2 = open_dialog(window, monkeypatch)
    assert "COMMITTED" in d2.status_label.text() and d2.template_combo.currentIndex() == -1
    assert w.naming_host.initialization_observation.phase is InitializationPhase.READY


def test_reopen_while_initialize_pending_shows_same_owner(window, monkeypatch):
    w, r, _ = window
    d = creating(window, monkeypatch)
    pending, calls = w.naming_host.session.state.pending, len(r.calls)
    delete(d)
    d2 = open_dialog(window, monkeypatch)
    assert "INITIALIZE" in d2.status_label.text() and not d2.new_button.isEnabled()
    assert w.naming_host.session.state.pending is pending and len(r.calls) == calls
    assert not d2.close()
    assert w.naming_host.session.state.cancellation_requested
    terminal = r.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    assert w.naming_host.initialization_observation.result is terminal
    assert "UNKNOWN" in d2.status_label.text() and len(r.calls) == calls


@pytest.mark.parametrize("owner", ["dialog", "button"])
@pytest.mark.parametrize("outcome,code", [(Outcome.NOT_COMMITTED, "cancelled_before_commit"),
    (Outcome.UNKNOWN, "commit_outcome_unknown")])
def test_cancel_never_rewrites_failed_or_unknown_terminal(window, monkeypatch, owner, outcome, code):
    w, r, _ = window
    d = creating(window, monkeypatch)
    if owner == "dialog":
        assert not d.close()
    else:
        d.cancel_button.click()
    calls = len(r.calls)
    result = r.finish(code=code, outcome=outcome)
    assert w.naming_host.initialization_observation.result is result
    assert w.naming_host.session.state.outcomes[-1] is result
    assert outcome.value.upper() in d.status_label.text() and len(r.calls) == calls
    assert bool(w.naming_host.session.state.reconciliations) == (outcome is Outcome.UNKNOWN)
    assert w.controller.naming_configuration is None


def test_obsolete_handoff_retains_created_library_status(window, monkeypatch):
    w, r, shared = window
    d = creating(window, monkeypatch)
    w.controller.set_template_text("newer {title}")
    calls = len(r.calls)
    r.finish(committed(shared.token.path))
    assert w.naming_host.initialization_observation.phase is InitializationPhase.CREATED_INCOMPLETE
    assert len(r.calls) == calls and w.naming_host.session.state.library_draft is not None
    assert "handoff 未完成" in d.status_label.text() and "COMMITTED" in d.status_label.text()
    d.reject()
    d2 = open_dialog(window, monkeypatch)
    assert not d2.initialize_button.isEnabled() and "重新啟動" in d2.status_label.text()
    assert w.controller.template_text == "newer {title}"


@pytest.mark.parametrize("code", ["permission_denied", "invalid_document", "unsupported_schema"])
def test_child_load_failure_preserves_created_evidence(window, monkeypatch, code):
    w, r, shared = window
    d = creating(window, monkeypatch)
    created = r.finish(committed(shared.token.path))
    r.finish(code=code)
    assert "COMMITTED" in d.status_label.text() and code in d.status_label.text()
    assert "handoff 未完成" in d.status_label.text()
    assert not d.save_button.isEnabled() and not d.adopt_button.isEnabled()
    assert w.naming_host.initialization_observation.result is created
    assert w.controller.naming_configuration is None


def test_duplicate_terminal_cannot_create_second_child(window, monkeypatch):
    w, r, shared = window
    d = creating(window, monkeypatch)
    old_index = len(r.calls) - 1
    result = r.finish(committed(shared.token.path))
    child = w.naming_host.session.state.pending
    calls = len(r.calls)
    r.calls[old_index][2](result)
    assert w.naming_host.session.state.pending is child and len(r.calls) == calls
    r.finish(committed(shared.token.path))
    r.calls[old_index][2](result)
    assert w.naming_host.initialization_observation.result is result
    assert w.naming_host.candidate_preview.eligible and d.template_combo.currentIndex() == -1
    assert len(r.calls) == calls


def test_independent_preview_close_does_not_cancel_old_initialization(window, monkeypatch):
    w, r, shared = window
    d = fresh(window, monkeypatch)
    init = w.naming_host.initialization_observation
    other = shared.token.path.with_name("other.json")
    d.preview_path(other)
    assert not d.close()
    assert w.naming_host.session.state.cancellation_requested
    assert w.naming_host.initialization_observation == init
    r.finish(MissingNamingLibrary(other))
    assert not d.initialize_button.isEnabled()


def test_cancel_confirmation_declined_preserves_initialize(window, monkeypatch):
    w, r, _ = window
    d = creating(window, monkeypatch)
    monkeypatch.setattr(d, "_question", lambda _: False)
    state, calls, init = w.naming_host.session.state, len(r.calls), w.naming_host.initialization_observation
    d.cancel_button.click()
    assert w.naming_host.session.state is state and len(r.calls) == calls
    assert w.naming_host.initialization_observation == init


def test_foreign_dialog_owner_and_stale_missing_reject(window, monkeypatch):
    w, r, shared = window
    d = missing(window, monkeypatch)
    before, calls = dict(vars(w.controller)), len(r.calls)
    w.naming_host.cancel_candidate_preview()
    d._initialize()
    assert len(r.calls) == calls and vars(w.controller) == before
    d.preview_path(shared.token.path, new=True)
    r.finish(MissingNamingLibrary(shared.token.path))
    w.shared_library_dialog = None
    try:
        d._initialize()
        assert len(r.calls) == calls + 1 and vars(w.controller) == before
    finally:
        w.shared_library_dialog = d


def test_submission_failure_status_no_retry(window, monkeypatch):
    w, r, _ = window
    d = missing(window, monkeypatch)
    r.reject = True
    calls = len(r.calls)
    d.initialize_button.click()
    assert w.naming_host.session.state.pending is None
    assert not d.initialize_button.isEnabled() and not d.new_button.isEnabled()
    assert "重新啟動" in d.status_label.text() and "submission_failed" in d.status_label.text()
    d._initialize()
    assert len(r.calls) == calls
    r.reject = False


def test_connection_takes_over_cancel_and_adoption_preserves_local_state(window, monkeypatch, tmp_path):
    w, r, shared = window
    _, execution = seed_plan_and_undo(w.controller, tmp_path)
    extraction = w.controller.extraction_rules
    d = fresh(window, monkeypatch)
    init = w.naming_host.initialization_observation
    d.template_combo.setCurrentIndex(d.template_combo.findData("builtin.downloader"))
    d.save_button.click()
    assert w.naming_host.session.state.pending.operation is Operation.SAVE
    d.cancel_button.click()
    assert w.naming_host.session.state.cancellation_requested
    assert w.naming_host.initialization_observation == init
    saved = r.finish()
    assert w.naming_host.connection_observation.committed_save is saved
    assert w.naming_host.session.state.pending is None
    assert w.controller.undoable_execution is execution and w.controller.extraction_rules == extraction


def test_complete_creation_connection_review_adoption(window, monkeypatch, tmp_path):
    w, r, shared = window
    _, execution = seed_plan_and_undo(w.controller, tmp_path)
    extraction = w.controller.extraction_rules
    d = fresh(window, monkeypatch)
    d.template_combo.setCurrentIndex(d.template_combo.findData("builtin.downloader"))
    d.save_button.click()
    r.finish()
    assert w.controller.naming_configuration is None and not w.controller.naming_ready
    r.finish(committed(shared.token.path))
    assert d.adopt_button.isEnabled()
    d.adopt_button.click()
    assert w.controller.naming_readiness is NamingReadiness.SHARED_READY
    assert w.template_selector.currentData() == "builtin.downloader" and w.manager_button.isEnabled()
    assert w.controller.undoable_execution is execution and w.controller.extraction_rules == extraction


@pytest.mark.parametrize("action", ["unconnected", "later", "adopt", "conflict"])
def test_native_creation_restart_and_persisted_bytes(qtbot, tmp_path, monkeypatch, action):
    from music_renamer_gui.settings import ApplicationSettings, ApplicationSettingsStore
    path, binding_path, local = tmp_path / "全新 Library.json", tmp_path / "binding.json", tmp_path / "legacy.json"
    ApplicationSettingsStore(local).save(ApplicationSettings())
    legacy_bytes = local.read_bytes()
    w = MainWindow(ApplicationController())
    qtbot.addWidget(w)
    monkeypatch.setattr(w, "_confirm_unresolved_exit", lambda: True)
    w.start_naming_startup(binding_path=binding_path)
    qtbot.waitUntil(lambda: w.controller.naming_ready)
    w._shared_library_requested()
    d = w.shared_library_dialog
    monkeypatch.setattr(d, "_question", lambda _: True)
    d.preview_path(path, new=True)
    qtbot.waitUntil(lambda: d.initialize_button.isEnabled())
    assert not path.exists() and not binding_path.exists()
    d.initialize_button.click()
    qtbot.waitUntil(lambda: w.naming_host.initialization_observation.phase is InitializationPhase.READY)
    assert NamingLibraryStore(path).load().library == NamingLibrary()
    created_bytes = path.read_bytes()
    assert d.template_combo.currentIndex() == -1 and not binding_path.exists()
    if action != "unconnected":
        if action == "conflict":
            from music_renamer_gui.naming_binding import NamingBinding
            from music_renamer_gui.naming_binding import MissingNamingBinding
            NamingBindingStore(binding_path).save(NamingBinding(), MissingNamingBinding(binding_path))
        d.template_combo.setCurrentIndex(d.template_combo.findData("builtin.downloader"))
        d.save_button.click()
        qtbot.waitUntil(lambda: w.naming_host.session.state.pending is None)
        if action == "conflict":
            assert "already_exists" in d.status_label.text()
            assert not d.adopt_button.isEnabled()
            d.reject()
        else:
            assert d.adopt_button.isEnabled()
            (d.later_button if action == "later" else d.adopt_button).click()
    else:
        d.reject()
    assert w.close()
    restarted = MainWindow(ApplicationController())
    qtbot.addWidget(restarted)
    restarted.start_naming_startup(binding_path=binding_path)
    qtbot.waitUntil(lambda: restarted.controller.naming_readiness is not NamingReadiness.PENDING)
    assert restarted.controller.naming_readiness is (
        NamingReadiness.SHARED_READY if action in ("later", "adopt") else NamingReadiness.LEGACY_READY)
    assert path.read_bytes() == created_bytes and local.read_bytes() == legacy_bytes
    assert restarted.close()


@pytest.mark.parametrize("corrupt", [False, True])
def test_native_concurrent_creator_never_overwritten(qtbot, tmp_path, monkeypatch, corrupt):
    path = tmp_path / "競爭 Library.json"
    w = MainWindow(ApplicationController())
    qtbot.addWidget(w)
    monkeypatch.setattr(w, "_confirm_unresolved_exit", lambda: True)
    w.start_naming_startup(binding_path=tmp_path / "binding.json")
    qtbot.waitUntil(lambda: w.controller.naming_ready)
    w._shared_library_requested()
    d = w.shared_library_dialog
    monkeypatch.setattr(d, "_question", lambda _: True)
    d.preview_path(path, new=True)
    qtbot.waitUntil(lambda: d.initialize_button.isEnabled())
    if corrupt:
        path.write_bytes(b"external invalid JSON")
    else:
        NamingLibraryStore(path).initialize(NamingLibrary())
    original = path.read_bytes()
    d.initialize_button.click()
    qtbot.waitUntil(lambda: w.naming_host.session.state.pending is None)
    assert path.read_bytes() == original
    assert "already_exists" in d.status_label.text() and "NOT_COMMITTED" in d.status_label.text()
    assert not d.initialize_button.isEnabled() and not d.adopt_button.isEnabled()
    assert not w.naming_host.session.binding_path.exists()
    assert w.controller.naming_readiness is NamingReadiness.LEGACY_READY
    d.reject()
    assert w.close()

"""First connection persists Binding, reviews Library, never adopts or uses media."""

from dataclasses import FrozenInstanceError, replace
from threading import Event, Thread
from uuid import uuid4

import pytest

from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary, NamingLibraryStore
from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.naming_application import NamingApplicationHost, SelectionPhase
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, MissingNamingBinding, NamingBinding, NamingBindingStore,
    NamingMode,
)
from music_renamer_gui.naming_session import (
    NamingSessionError, Operation, Outcome, Resource, StoreFailure, StoreResult, SubmissionRejected,
)
from music_renamer_gui.settings import ExtractionRuleConfig


@pytest.fixture(autouse=True)
def isolation(monkeypatch, tmp_path):
    from music_renamer_core import MutagenMetadataReader, RenameExecutor, UndoExecutor
    def forbidden(*args, **kwargs):
        raise AssertionError("No media operations in connection tests")
    monkeypatch.setattr(MutagenMetadataReader, "read", forbidden)
    monkeypatch.setattr(RenameExecutor, "execute", forbidden)
    monkeypatch.setattr(UndoExecutor, "undo", forbidden)
    appdata = tmp_path / "unused-appdata"
    monkeypatch.setenv("APPDATA", str(appdata))
    yield
    assert not appdata.exists()


class Runner:
    def __init__(self):
        self.calls = []
        self.reject = False

    def submit(self, request, cancellation, callback):
        if self.reject:
            raise SubmissionRejected("submission_failed")
        self.calls.append((request, cancellation, callback))

    def finish(self, observation=None, *, code=None, outcome=None, index=-1):
        request, _, callback = self.calls[index]
        outcome = outcome or (Outcome.READ_ONLY if request.operation is Operation.LOAD else
                             Outcome.NOT_COMMITTED if code else Outcome.COMMITTED)
        if observation is None and code is None:
            observation = LoadedNamingBinding(request.candidate, BindingToken(request.path, "c" * 64))
        result = StoreResult(request, outcome, observation,
            StoreFailure(code, request.operation.value, request.path) if code else None)
        callback(result)
        return result


def library(path, revision=0, digest="a", *, missing_id=False):
    return LoadedNamingLibrary(NamingLibrary(revision=revision, templates=() if missing_id else (
        TemplateDefinition("custom.one", "One", "{title}"),)), LibraryToken(path, revision, digest * 64))


def values(c):
    return (c.template_text, c.artist_alias_rules, c.title_cleanup_rules, c.extraction_rules,
            c.input_revision, c.naming_configuration, c.undoable_execution, c.undo_executor)


@pytest.fixture
def ready(qapp, tmp_path):
    runner = Runner()
    current = [lambda: True]
    c = ApplicationController(extraction_rules=ExtractionRuleConfig(True, False))
    c.set_template_text("working {title}")
    host = NamingApplicationHost(c, binding_path=tmp_path / "binding.json", runner=runner,
        owner_current=lambda: current[0]())
    host.start()
    runner.finish(MissingNamingBinding(host.session.binding_path))
    host.request_candidate_preview(tmp_path / "library.json")
    original = library(tmp_path / "library.json")
    runner.finish(original)
    yield host, runner, original, current
    current[0] = lambda: True
    host.request_close()
    if host.session.state.pending:
        runner.finish(code="cancelled_read")
    host.request_close()


@pytest.mark.parametrize("legacy", [False, True])
def test_connect_cas_review_without_activation(ready, legacy):
    h, r, original, _ = ready
    if legacy:
        h.session.load_binding()
        r.finish(LoadedNamingBinding(NamingBinding(), BindingToken(h.session.binding_path, "b" * 64)))
        h.request_candidate_preview(original.token.path)
        r.finish(original)
    before, binding = values(h.controller), h.session.state.binding
    preview = h.candidate_preview
    identity = h.request_library_connection(preview.intent_id, "custom.one")
    request = h.session.state.pending
    assert request.resource is Resource.BINDING and request.operation is Operation.SAVE
    assert request.expected == (binding.token if legacy else binding)
    assert request.candidate.library_path == str(original.token.path)
    assert request.candidate.selected_template_id == "custom.one"
    assert not h.candidate_preview.eligible
    assert h.controller.naming_readiness is NamingReadiness.PENDING
    committed = r.finish()
    assert h.connection_observation.committed_save is committed
    assert h.session.state.pending.resource is Resource.LIBRARY
    assert h.session.state.pending.operation is Operation.LOAD
    reviewed = library(original.token.path)
    terminal = r.finish(reviewed)
    view = h.connection_observation
    assert view.connection_id == identity and view.phase is SelectionPhase.REVIEW_READY
    assert view.review_id != preview.intent_id
    assert view.review_result is terminal and view.review_library is reviewed
    assert not view.token_changed and view.requires_confirmation
    assert values(h.controller) == before and not h.controller.naming_ready
    assert sum(call[0].operation is Operation.SAVE for call in r.calls) == 1
    with pytest.raises(FrozenInstanceError):
        view.review_id = uuid4()
    with pytest.raises(NamingSessionError):
        h.adopt_selection_sources(view.review_id)
    assert values(h.controller) == before


@pytest.mark.parametrize("selected", [None, "", "custom.absent", "not valid"])
def test_invalid_selection_zero_mutation(ready, selected):
    h, r, _, _ = ready
    state, before, calls = h.session.state, dict(vars(h.controller)), len(r.calls)
    with pytest.raises(Exception):
        h.request_library_connection(h.candidate_preview.intent_id, selected)
    assert h.session.state is state and vars(h.controller) == before and len(r.calls) == calls


@pytest.mark.parametrize("reason", ["foreign", "revision", "superseded", "cancelled"])
def test_invalid_preview_rejected(ready, reason):
    h, r, original, _ = ready
    identity = h.candidate_preview.intent_id
    if reason == "foreign":
        identity = uuid4()
    elif reason == "revision":
        h.controller.set_template_text("newer {title}")
    elif reason == "superseded":
        h.request_candidate_preview(original.token.path)
        r.finish(original)
    else:
        h.cancel_candidate_preview()
    state, before, calls = h.session.state, dict(vars(h.controller)), len(r.calls)
    with pytest.raises(NamingSessionError):
        h.request_library_connection(identity, "custom.one")
    assert h.session.state is state and vars(h.controller) == before and len(r.calls) == calls


@pytest.mark.parametrize("code,outcome", [
    ("already_exists", Outcome.NOT_COMMITTED), ("stale_binding", Outcome.NOT_COMMITTED),
    ("permission_denied", Outcome.NOT_COMMITTED), ("cancelled_before_commit", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN),
])
def test_save_failure_no_retry_or_activation(ready, code, outcome):
    h, r, _, _ = ready
    before = values(h.controller)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    result = r.finish(code=code, outcome=outcome)
    view = h.connection_observation
    assert view.failure.code == code and view.phase is SelectionPhase.BLOCKED
    assert result is h.session.state.outcomes[-1]
    assert result.outcome is outcome and view.committed_save is None
    assert h.controller.naming_readiness is NamingReadiness.BLOCKED
    assert h.session.state.pending is None and len(r.calls) == 3
    assert values(h.controller) == before
    with pytest.raises(NamingSessionError):
        h.request_library_connection(view.connection_id, "custom.one")


@pytest.mark.parametrize("code", ["invalid_document", "unsupported_schema", "permission_denied"])
def test_committed_review_failure_retains_persistence(ready, code):
    h, r, _, _ = ready
    before = values(h.controller)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    committed = r.finish()
    r.finish(code=code)
    assert h.connection_observation.committed_save is committed
    assert h.connection_observation.failure.code == code
    assert h.session.state.binding is committed.observation
    assert values(h.controller) == before and h.controller.naming_readiness is NamingReadiness.BLOCKED


@pytest.mark.parametrize("missing", [False, True])
def test_changed_review_token_and_missing_selection(ready, missing):
    h, r, original, _ = ready
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    r.finish()
    # Same revision, different raw hash still invalidates original confirmation.
    changed = library(original.token.path, digest="d", missing_id=missing)
    r.finish(changed)
    view = h.connection_observation
    if missing:
        assert view.phase is SelectionPhase.BLOCKED and view.review_library is None
    else:
        assert view.phase is SelectionPhase.REVIEW_READY and view.token_changed
        assert view.requires_confirmation and view.review_library is changed
    assert h.controller.naming_configuration is None


@pytest.mark.parametrize("source", ["same", "other-id", "other-path", "legacy", "missing"])
def test_unknown_reconciliation_read_only(ready, source):
    h, r, original, _ = ready
    identity = h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    failed = r.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    h.reload_connection_sources(identity)
    assert h.session.state.pending.reconciliation
    path = original.token.path.with_name("other.json") if source == "other-path" else original.token.path
    observed = LoadedNamingBinding(NamingBinding(NamingMode.SHARED, str(path),
        "custom.other" if source == "other-id" else "custom.one"), BindingToken(h.session.binding_path, "e" * 64))
    if source == "legacy":
        observed = LoadedNamingBinding(NamingBinding(), BindingToken(h.session.binding_path, "e" * 64))
    elif source == "missing":
        observed = MissingNamingBinding(h.session.binding_path)
    r.finish(observed)
    if source == "same":
        r.finish(original)
        assert h.connection_observation.phase is SelectionPhase.REVIEW_READY
    else:
        assert h.connection_observation.phase is SelectionPhase.BLOCKED
        assert h.connection_observation.failure.code == "connection_source_mismatch"
    assert h.session.state.reconciliations[0].result is failed
    assert failed.outcome is Outcome.UNKNOWN
    assert sum(call[0].operation is Operation.SAVE for call in r.calls) == 1
    assert h.controller.naming_configuration is None


@pytest.mark.parametrize("stage", ["before", "save", "review", "ready"])
def test_close_never_late_progress_or_activation(ready, stage):
    h, r, original, _ = ready
    before = values(h.controller)
    if stage == "before":
        h.changed.connect(lambda: h.request_close())
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    if stage == "before":
        assert len(r.calls) == 2 and h.session.state.pending is None
    else:
        if stage != "save":
            r.finish()
        if stage == "ready":
            r.finish(original)
        allowed = h.request_close()
        assert allowed == (stage == "ready")
        calls = len(r.calls)
        if stage == "save":
            committed = r.finish()
            assert h.connection_observation.committed_save is committed
        elif stage == "review":
            r.finish(original)
        assert len(r.calls) == calls
    assert values(h.controller) == before and h.controller.naming_configuration is None


def test_submission_rejection_not_permanent_saving(ready):
    h, r, _, _ = ready
    r.reject = True
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    assert h.session.state.pending is None
    assert h.connection_observation.phase is SelectionPhase.BLOCKED
    assert h.connection_observation.failure.code == "submission_failed"


def test_foreign_duplicate_stale_results_do_not_progress(ready):
    h, r, original, _ = ready
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    request = h.session.state.pending
    wrong = replace(request, operation_id=uuid4())
    assert not h.receive(StoreResult(wrong, Outcome.NOT_COMMITTED,
        failure=StoreFailure("io_error", "save", wrong.path)))
    assert h.session.state.pending is request
    committed = r.finish()
    assert not h.receive(committed)
    h.controller.set_template_text("newer {title}")
    before = dict(vars(h.controller))
    r.finish(original)
    assert vars(h.controller) == before
    assert h.connection_observation.phase is SelectionPhase.OBSOLETE


@pytest.mark.parametrize("legacy", [False, True])
def test_native_connect_and_restart(qtbot, tmp_path, legacy):
    path, bp = tmp_path / "library.json", tmp_path / "binding.json"
    initial = NamingLibraryStore(path).initialize(library(path).library)
    store = NamingBindingStore(bp)
    if legacy:
        store.save(NamingBinding(), store.load())
    raw = path.read_bytes()
    local = tmp_path / "local-settings.json"
    local.write_bytes(b"preserved legacy settings")
    h = NamingApplicationHost(ApplicationController(), binding_path=bp)
    h.start()
    qtbot.waitUntil(lambda: h.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    h.request_candidate_preview(path)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    before = values(h.controller)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    assert h.connection_observation.phase is SelectionPhase.REVIEW_READY
    assert store.load().binding.mode is NamingMode.SHARED
    assert values(h.controller) == before and not h.controller.naming_ready
    assert h.connection_observation.review_library.token == initial.token
    assert path.read_bytes() == raw and local.read_bytes() == b"preserved legacy settings"
    assert h.request_close()
    restarted = NamingApplicationHost(ApplicationController(), binding_path=bp)
    restarted.start()
    qtbot.waitUntil(lambda: restarted.controller.naming_readiness is NamingReadiness.SHARED_READY)
    assert restarted.controller.template_text == "{title}"
    assert path.read_bytes() == raw and local.read_bytes() == b"preserved legacy settings"
    assert restarted.request_close()


@pytest.mark.parametrize("busy", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_media_busy_cannot_admit_connection(ready, busy):
    h, r, _, _ = ready
    identity = h.candidate_preview.intent_id
    h.controller.set_busy_task(busy)
    before, state, calls = dict(vars(h.controller)), h.session.state, len(r.calls)
    try:
        with pytest.raises(NamingSessionError, match="media_busy"):
            h.request_library_connection(identity, "custom.one")
        assert vars(h.controller) == before and h.session.state is state and len(r.calls) == calls
    finally:
        h.controller.set_busy_task(BusyTask.NONE)


@pytest.mark.parametrize("action", ["close", "revision", "cancel"])
def test_reentrant_admission_notification_never_submits(ready, action):
    h, r, _, _ = ready
    def invalidate():
        if action == "close":
            assert not h.request_close()
        elif action == "revision":
            h.controller.set_template_text("newer {title}")
        elif h.connection_observation.phase is not SelectionPhase.OBSOLETE:
            h.cancel_library_connection(h.connection_observation.connection_id)
    h.changed.connect(invalidate)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    assert len(r.calls) == 2 and h.session.state.pending is None
    assert h.connection_observation.phase is SelectionPhase.OBSOLETE
    assert h.controller.naming_configuration is None


def test_last_ownership_callback_close_rejects_before_mutation(ready):
    h, r, _, current = ready
    preview = h.candidate_preview
    before, state = dict(vars(h.controller)), h.session.state
    count = [0]
    def callback():
        count[0] += 1
        if count[0] == 2:
            assert h.request_close()
        return True
    current[0] = callback
    with pytest.raises(NamingSessionError):
        h.request_library_connection(preview.intent_id, "custom.one")
    assert vars(h.controller) == before and h.session.state is state and len(r.calls) == 2


def test_pending_connection_and_candidate_requests_are_not_queued(ready):
    h, r, _, _ = ready
    preview = h.candidate_preview
    identity = h.request_library_connection(preview.intent_id, "custom.one")
    request = h.session.state.pending
    for action in (lambda: h.request_library_connection(preview.intent_id, "custom.one"),
                   lambda: h.request_candidate_preview(preview.path),
                   lambda: h.reload_connection_sources(identity)):
        with pytest.raises(NamingSessionError, match="busy"):
            action()
    assert h.session.state.pending is request and len(r.calls) == 3


@pytest.mark.parametrize("committed", [False, True])
def test_cancel_pending_save_retains_true_outcome(ready, committed):
    h, r, _, _ = ready
    identity = h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    request = h.session.state.pending
    h.cancel_library_connection(identity)
    assert h.session.state.pending is request and r.calls[-1][1].is_set()
    result = r.finish() if committed else r.finish(code="cancelled_before_commit")
    assert h.session.state.outcomes[-1] is result
    assert (h.connection_observation.committed_save is result) == committed
    assert len(r.calls) == 3 and h.controller.naming_configuration is None


@pytest.mark.parametrize("change", ["revision", "generation", "binding_generation", "owner"])
def test_obsolete_save_records_commit_without_progress(ready, change):
    h, r, _, current = ready
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    if change == "revision":
        h.controller.set_template_text("newer {title}")
    elif change == "generation":
        h.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new owner")
    elif change == "binding_generation":
        # The same resource's write draft cannot be edited; editing the Library
        # intent still invalidates the session-wide generation legally.
        h.session.discard_draft(Resource.LIBRARY)
    else:
        current[0] = lambda: False
    before = dict(vars(h.controller))
    result = r.finish()
    assert h.session.state.outcomes[-1] is result
    assert h.connection_observation.committed_save is result
    assert h.connection_observation.phase is SelectionPhase.OBSOLETE
    assert vars(h.controller) == before and len(r.calls) == 3


def test_review_reload_new_identity_no_save_or_rebase(ready):
    h, r, original, _ = ready
    identity = h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    r.finish()
    r.finish(original)
    old = h.connection_observation
    draft = h.session.state.binding_draft
    h.reload_connection_sources(identity)
    r.finish(h.session.state.binding)
    assert h.connection_observation.review_library is None
    r.finish(original)
    new = h.connection_observation
    assert new.review_id != old.review_id and new.review_result is not old.review_result
    assert new.review_library is original
    assert h.session.state.binding_draft is draft
    assert sum(call[0].operation is Operation.SAVE for call in r.calls) == 1


def test_connection_reservation_and_wrong_thread(ready):
    h, r, _, current = ready
    preview_id = h.candidate_preview.intent_id
    check = h.close_preflight()
    errors = []
    def reserved():
        try:
            h.request_library_connection(preview_id, "custom.one")
        except NamingSessionError as error:
            errors.append(error.code)
        return False
    current[0] = reserved
    assert not commit_naming_close(check)
    assert errors == ["busy"] and len(r.calls) == 2
    current[0] = lambda: True
    def foreign():
        try:
            h.request_library_connection(preview_id, "custom.one")
        except NamingSessionError as error:
            errors.append(error.code)
    worker = Thread(target=foreign)
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive() and errors[-1] == "wrong_thread" and len(r.calls) == 2


def test_gate_invalidates_preview_keeps_undo_and_local_values(ready, tmp_path):
    from datetime import datetime, timezone
    from music_renamer_core import RenamePlan, ExecutionResult, PreflightResult, TransactionOutcome
    h, r, original, _ = ready
    c = h.controller
    c.select_folder(tmp_path)
    # Inputs changed, so acquire a fresh Preview before connection consent.
    h.request_candidate_preview(original.token.path)
    r.finish(original)
    plan = RenamePlan(())
    assert c.accept_plan(plan, revision=c.input_revision, naming_generation=c.naming_generation)
    now = datetime.now(timezone.utc)
    result = ExecutionResult(uuid4(), plan.plan_id, now, now, TransactionOutcome.SUCCEEDED, ())
    c.record_execution_result(result)
    c.latest_preflight = PreflightResult(plan.plan_id, now, ())
    before, generation = values(c), c.naming_generation
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    assert c.active_plan is None and c.latest_preflight is None
    assert c.naming_generation == generation + 1 and values(c) == before
    assert not c.accept_plan(plan, revision=c.input_revision, naming_generation=generation)
    r.finish()
    r.finish(original)
    assert c.undoable_execution is result and values(c) == before


@pytest.mark.parametrize("legacy", [False, True])
def test_native_binding_cas_external_writer(qtbot, tmp_path, legacy):
    path, bp = tmp_path / "library.json", tmp_path / "binding.json"
    NamingLibraryStore(path).initialize(library(path).library)
    store = NamingBindingStore(bp)
    if legacy:
        store.save(NamingBinding(), store.load())
    entered, release = Event(), Event()
    class PausedBindingStore(NamingBindingStore):
        def save(self, *args, **kwargs):
            entered.set()
            assert release.wait(10)
            return super().save(*args, **kwargs)
    runner = ThreadPoolStoreRunner(binding_factory=PausedBindingStore)
    h = NamingApplicationHost(ApplicationController(), binding_path=bp, runner=runner)
    h.start()
    qtbot.waitUntil(lambda: h.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    h.request_candidate_preview(path)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    try:
        qtbot.waitUntil(entered.is_set)
        observed = store.load()
        expected = observed.token if isinstance(observed, LoadedNamingBinding) else observed
        external = store.save(NamingBinding(NamingMode.SHARED, str(path), "custom.one"), expected)
        raw = bp.read_bytes()
    finally:
        release.set()
        qtbot.waitUntil(lambda: h.session.state.pending is None)
    assert h.connection_observation.failure.code == ("stale_binding" if legacy else "already_exists")
    assert bp.read_bytes() == raw and store.load() == external
    assert h.controller.naming_configuration is None
    assert h.request_close()


@pytest.mark.parametrize("stage,outcome", [
    ("save", Outcome.COMMITTED), ("save", Outcome.UNKNOWN), ("load", Outcome.READ_ONLY),
])
def test_terminal_owner_callback_close_cancellation_stops_progress(ready, stage, outcome):
    h, r, original, current = ready
    before = values(h.controller)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    committed = r.finish() if stage == "load" else None
    calls = len(r.calls)
    request, cancellation, _ = r.calls[-1]
    close_results = []

    def cancel_from_owner():
        current[0] = lambda: True
        close_results.append(commit_naming_close(h.close_preflight()))
        assert h.session.state.pending is request
        assert h.session.state.cancellation_requested
        return True

    current[0] = cancel_from_owner
    result = (r.finish(code="commit_outcome_unknown", outcome=outcome)
              if outcome is Outcome.UNKNOWN else
              r.finish(original) if stage == "load" else r.finish())
    assert close_results == [False] and cancellation.is_set()
    assert h.session.state.outcomes[-1] is result and result.outcome is outcome
    assert len(r.calls) == calls and h.session.state.pending is None
    view = h.connection_observation
    assert view.phase is SelectionPhase.BLOCKED
    assert view.review_id is None and view.review_result is None and view.review_library is None
    assert view.committed_save is (committed if stage == "load" else
                                   result if outcome is Outcome.COMMITTED else None)
    if outcome is Outcome.UNKNOWN:
        assert view.unresolved[0].result is result
    assert h.controller.naming_readiness is NamingReadiness.BLOCKED
    assert values(h.controller) == before


@pytest.mark.parametrize("change", ["generation", "revision", "close", "session"])
def test_dispatch_owner_exception_cannot_reauthorize_obsolete_connection(ready, change):
    h, r, _, current = ready
    preview_id = h.candidate_preview.intent_id
    checkpoint = []

    def fail_owner():
        current[0] = lambda: True
        if change == "generation":
            h.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="newer_owner_state")
        elif change == "revision":
            h.controller.set_template_text("newer input {title}")
        elif change == "close":
            assert not h.request_close()  # Admission still owns close.
        else:
            h.session.discard_draft(Resource.LIBRARY)
        checkpoint.append((dict(vars(h.controller)), h.session.state))
        raise RuntimeError("ownership callback failed")

    def arm():
        current[0] = fail_owner

    h.changed.connect(arm)
    try:
        identity = h.request_library_connection(preview_id, "custom.one")
    finally:
        h.changed.disconnect(arm)
        current[0] = lambda: True
    assert len(checkpoint) == 1
    assert vars(h.controller) == checkpoint[0][0]
    assert h.session.state is checkpoint[0][1]
    assert len(r.calls) == 2 and h.session.state.pending is None
    with pytest.raises(NamingSessionError):
        h.reload_connection_sources(identity)
    assert vars(h.controller) == checkpoint[0][0] and len(r.calls) == 2


def test_current_dispatch_owner_exception_still_reports_failure(ready):
    h, r, _, current = ready
    preview_id = h.candidate_preview.intent_id

    def fail_owner():
        current[0] = lambda: True
        raise RuntimeError("ownership callback failed")

    def arm():
        current[0] = fail_owner

    h.changed.connect(arm)
    h.request_library_connection(preview_id, "custom.one")
    h.changed.disconnect(arm)
    current[0] = lambda: True
    assert h.connection_observation.failure.code == "unexpected_error"
    assert h.controller.naming_readiness is NamingReadiness.BLOCKED
    assert len(r.calls) == 2 and h.session.state.pending is None


@pytest.mark.parametrize("callback_number", [1, 2])
def test_connection_exception_before_draft_propagates_without_mutation(ready, callback_number):
    h, r, _, current = ready
    preview_id = h.candidate_preview.intent_id
    before, state = dict(vars(h.controller)), h.session.state

    calls = []

    def fail_owner():
        calls.append(True)
        if len(calls) == callback_number:
            raise RuntimeError("before draft")
        return True

    current[0] = fail_owner
    with pytest.raises(RuntimeError, match="before draft"):
        h.request_library_connection(preview_id, "custom.one")
    current[0] = lambda: True
    assert vars(h.controller) == before and h.session.state is state and len(r.calls) == 2


@pytest.mark.parametrize("outcome", [Outcome.COMMITTED, Outcome.UNKNOWN])
@pytest.mark.parametrize("obsolete", [False, True])
def test_submission_exception_preserves_real_pending_and_terminal(ready, monkeypatch, outcome, obsolete):
    h, r, _, _ = ready
    submit = r.submit
    checkpoint = []

    def submitted_then_failed(*args):
        submit(*args)
        if obsolete:
            h.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="newer_pending_owner")
        checkpoint.append(dict(vars(h.controller)))
        raise RuntimeError("after submission")

    monkeypatch.setattr(r, "submit", submitted_then_failed)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    request, cancellation, _ = r.calls[-1]
    assert h.session.state.pending is request and cancellation.is_set()
    assert h.delivery_failure == "after submission"
    assert vars(h.controller) == checkpoint[0]
    result = (r.finish() if outcome is Outcome.COMMITTED else
              r.finish(code="commit_outcome_unknown", outcome=outcome))
    assert h.session.state.outcomes[-1] is result and result.outcome is outcome
    assert h.session.state.pending is None and len(r.calls) == 3
    assert h.connection_observation.review_id is None
    if obsolete:
        assert vars(h.controller) == checkpoint[0]
    if outcome is Outcome.UNKNOWN:
        assert h.session.state.reconciliations[0].result is result
    else:
        assert h.connection_observation.committed_save is result

"""Isolated Host initialization; no real APPDATA or media operations."""

from dataclasses import FrozenInstanceError, replace
from uuid import uuid4

import pytest

from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
)
from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.naming_application import NamingApplicationHost, InitializationPhase
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, MissingNamingBinding, NamingBinding,
)
from music_renamer_gui.naming_session import (
    NamingSession, NamingSessionError, Operation, Outcome, Resource, StoreResult, SubmissionRejected,
)
from music_renamer_gui.naming_close import commit_naming_close
from test_gui_naming_connection import Runner, isolation, ready, values


@pytest.fixture
def missing(ready):
    h, r, original, current = ready
    path = original.token.path.with_name("new-library.json")
    h.request_candidate_preview(path)
    terminal = r.finish(MissingNamingLibrary(path))
    view = h.candidate_preview
    assert view.result is terminal and not view.eligible
    return h, r, path, current, view


def initialize(h, preview_id, confirm=True):
    return h.request_library_initialization(preview_id, confirm_initialize=confirm)


def committed(path):
    return LoadedNamingLibrary(NamingLibrary(), LibraryToken(path, 0, "d" * 64))


def test_initialize_commit_handoff_is_new_formal_candidate_load(missing):
    h, r, path, _, preview = missing
    before, binding = dict(vars(h.controller)), h.session.state.binding
    generation, binding_generation = h.session.state.draft_generation, h.session.state.binding_generation
    identity = initialize(h, preview.intent_id)
    request = h.session.state.pending
    assert request.operation is Operation.INITIALIZE and request.resource is Resource.LIBRARY
    assert request.candidate == NamingLibrary() and request.expected is None
    assert request.draft_generation == generation + 1
    assert h.session.state.library_draft.base_token is None
    assert h.initialization_observation.initialization_id == identity
    created = r.finish(committed(path))
    assert h.session.state.pending.operation is Operation.LOAD
    assert h.session.state.library_draft is None and h.session.state.binding_draft is None
    assert h.initialization_observation.result is created
    assert h.initialization_observation.candidate_id != preview.intent_id
    assert not h.candidate_preview.eligible
    loaded = r.finish(committed(path))
    fresh = h.candidate_preview
    assert fresh.eligible and fresh.result is loaded and fresh.result is not created
    assert fresh.intent_id == h.initialization_observation.candidate_id
    assert h.initialization_observation.phase.value == "ready"
    assert h.session.state.draft_generation == generation + 3
    assert h.session.state.binding_generation == binding_generation
    assert h.session.state.binding is binding and vars(h.controller) == before
    assert not any(x[0].resource is Resource.BINDING and x[0].operation is Operation.SAVE for x in r.calls)


def test_declined_initialize_is_side_effect_free(missing):
    h, r, _, current, preview = missing
    state, before, calls = h.session.state, dict(vars(h.controller)), len(r.calls)
    current[0] = lambda: pytest.fail("False confirmation called owner")
    try:
        assert initialize(h, preview.intent_id, False) is None
    finally:
        current[0] = lambda: True
    assert h.session.state is state and vars(h.controller) == before and len(r.calls) == calls
    assert h.initialization_observation is None and h.candidate_preview.result is preview.result


@pytest.mark.parametrize("confirmation", [None, 0, 1, "True", [], object()])
def test_confirmation_is_strict_bool(missing, confirmation):
    h, r, _, _, p = missing
    state, calls = h.session.state, len(r.calls)
    with pytest.raises(TypeError):
        initialize(h, p.intent_id, confirmation)
    assert h.session.state is state and len(r.calls) == calls


@pytest.mark.parametrize("identity", [None, "", "not-a-uuid", uuid4()])
def test_only_owned_missing_uuid_admitted(missing, identity):
    h, r, _, _, _ = missing
    state, before, calls = h.session.state, dict(vars(h.controller)), len(r.calls)
    with pytest.raises(NamingSessionError):
        initialize(h, identity)
    assert h.session.state is state and vars(h.controller) == before and len(r.calls) == calls


def test_loaded_preview_not_missing(ready):
    h, r, _, _ = ready
    state, calls = h.session.state, len(r.calls)
    with pytest.raises(NamingSessionError):
        initialize(h, h.candidate_preview.intent_id)
    assert h.session.state is state and len(r.calls) == calls


@pytest.mark.parametrize("invalidate", ["controller", "supersede", "cancel", "draft", "pending"])
def test_obsolete_missing_preview_rejected_before_mutation(missing, invalidate):
    h, r, path, _, p = missing
    if invalidate == "controller":
        h.controller.set_template_text("new {title}")
    elif invalidate == "supersede":
        h.request_candidate_preview(path.with_name("other.json"))
        r.finish(MissingNamingLibrary(path.with_name("other.json")))
    elif invalidate == "cancel":
        h.cancel_candidate_preview()
    elif invalidate == "draft":
        h.session.set_library_draft(NamingLibrary())
    else:
        h.request_candidate_preview(path)
    state, calls = h.session.state, len(r.calls)
    with pytest.raises(NamingSessionError):
        initialize(h, p.intent_id)
    assert h.session.state is state and len(r.calls) == calls


@pytest.mark.parametrize("legacy", [False, True])
def test_missing_and_legacy_binding_use_fixed_official_seed(missing, legacy):
    h, r, path, _, p = missing
    if legacy:
        h.session.load_binding()
        r.finish(LoadedNamingBinding(NamingBinding(), BindingToken(h.session.binding_path, "e" * 64)))
        h.request_candidate_preview(path)
        r.finish(MissingNamingLibrary(path))
        p = h.candidate_preview
    state, before = h.session.state, values(h.controller)
    identity = initialize(h, p.intent_id)
    request = h.session.state.pending
    assert request.path == path and request.candidate == NamingLibrary()
    assert request.candidate.artist_aliases == () and request.candidate.title_cleanup_rules == ()
    assert h.session.state.binding is state.binding and values(h.controller) == before
    assert h.session.state.binding_draft is None
    with pytest.raises(FrozenInstanceError):
        h.initialization_observation.path = path.with_name("wrong.json")
    with pytest.raises(NamingSessionError):
        initialize(h, p.intent_id)
    h.cancel_library_initialization(identity)
    r.finish(code="cancelled_before_commit")


@pytest.mark.parametrize("code,outcome", [
    ("already_exists", Outcome.NOT_COMMITTED), ("permission_denied", Outcome.NOT_COMMITTED),
    ("lock_timeout", Outcome.NOT_COMMITTED), ("invalid_document", Outcome.NOT_COMMITTED),
    ("io_error", Outcome.NOT_COMMITTED), ("commit_outcome_unknown", Outcome.UNKNOWN),
])
def test_failure_truth_no_successor_no_retry(missing, code, outcome):
    h, r, _, _, p = missing
    before, binding = dict(vars(h.controller)), h.session.state.binding
    initialize(h, p.intent_id)
    calls, draft = len(r.calls), h.session.state.library_draft
    result = r.finish(code=code, outcome=outcome)
    view = h.initialization_observation
    assert view.result is result and view.failure.code == code and view.phase is InitializationPhase.BLOCKED
    assert h.session.state.outcomes[-1] is result and h.session.state.pending is None
    assert h.session.state.library_draft is draft and h.session.state.binding is binding
    assert vars(h.controller) == before and len(r.calls) == calls
    assert bool(h.session.state.reconciliations) == (outcome is Outcome.UNKNOWN)
    with pytest.raises(NamingSessionError):
        initialize(h, p.intent_id)
    with pytest.raises(NamingSessionError):
        h.request_candidate_preview(p.path)
    assert len(r.calls) == calls


@pytest.mark.parametrize("action", ["cancel", "close", "new_controller_input", "exception"])
@pytest.mark.parametrize("terminal", ["committed", "unknown", "not_committed"])
def test_terminal_callback_preserves_truth_but_no_handoff(missing, action, terminal):
    h, r, path, current, p = missing
    identity = initialize(h, p.intent_id)
    before, calls = dict(vars(h.controller)), len(r.calls)
    def callback():
        current[0] = lambda: True
        if action == "cancel":
            h.cancel_library_initialization(identity)
        elif action == "close":
            assert not h.request_close()
        elif action == "new_controller_input":
            h.controller.set_template_text("new owner {title}")
        else:
            raise RuntimeError("ownership callback")
        return True
    current[0] = callback
    def deliver():
        if terminal == "committed":
            return r.finish(committed(path))
        return r.finish(code="commit_outcome_unknown" if terminal == "unknown" else "io_error",
            outcome=Outcome.UNKNOWN if terminal == "unknown" else Outcome.NOT_COMMITTED)
    if action == "exception":
        with pytest.raises(RuntimeError, match="ownership callback"):
            deliver()
    else:
        deliver()
    result = h.session.state.outcomes[-1]
    assert h.initialization_observation.result is result and result.request.operation is Operation.INITIALIZE
    assert h.session.state.pending is None and len(r.calls) == calls
    assert h.session.state.library_draft is not None
    assert h.controller.naming_readiness is NamingReadiness.LEGACY_READY
    if action != "new_controller_input":
        assert vars(h.controller) == before
    else:
        assert h.controller.template_text == "new owner {title}"
    assert result.outcome is {"committed": Outcome.COMMITTED, "unknown": Outcome.UNKNOWN,
                              "not_committed": Outcome.NOT_COMMITTED}[terminal]


@pytest.mark.parametrize("action", ["close", "cancel", "input", "nested", "exception"])
def test_admission_notification_cannot_submit_obsolete_write(missing, action):
    h, r, _, current, p = missing
    state, calls = h.session.state, len(r.calls)
    triggered = []
    def notification():
        if triggered:
            return
        triggered.append(True)
        identity = h.initialization_observation.initialization_id
        if action == "close":
            assert not h.request_close()
        elif action == "cancel":
            h.cancel_library_initialization(identity)
        elif action == "input":
            h.controller.set_template_text("new {title}")
        elif action == "nested":
            with pytest.raises(NamingSessionError):
                initialize(h, p.intent_id)
        else:
            current[0] = lambda: (_ for _ in ()).throw(RuntimeError("admission callback"))
    h.changed.connect(notification)
    try:
        if action == "nested":
            initialize(h, p.intent_id)
            assert len(r.calls) == calls + 1
            r.finish(code="cancelled_before_commit")
        else:
            with pytest.raises((NamingSessionError, RuntimeError)):
                initialize(h, p.intent_id)
            assert h.session.state is state and len(r.calls) == calls
    finally:
        current[0] = lambda: True
        h.changed.disconnect(notification)
    assert not h.close_preflight().admitting


def test_newer_draft_after_commit_is_never_discarded(missing):
    h, r, path, _, p = missing
    initialize(h, p.intent_id)
    changed = []
    def edit():
        view = h.initialization_observation
        if view.result is not None and not changed:
            changed.append(True)
            h.session.set_library_draft(NamingLibrary().add_template(TemplateDefinition("custom.new", "New", "{title}")))
    h.changed.connect(edit)
    calls = len(r.calls)
    try:
        result = r.finish(committed(path))
    finally:
        h.changed.disconnect(edit)
    assert h.initialization_observation.result is result
    assert h.initialization_observation.phase is InitializationPhase.CREATED_INCOMPLETE
    assert h.session.state.library_draft.library.resolve_template("custom.new").template == "{title}"
    assert len(r.calls) == calls


def test_foreign_duplicate_terminal_no_additional_submission(missing):
    h, r, path, _, p = missing
    initialize(h, p.intent_id)
    req = h.session.state.pending
    state, calls = h.session.state, len(r.calls)
    foreign = StoreResult(replace(req, operation_id=uuid4()), Outcome.COMMITTED, committed(path))
    assert not h.receive(foreign) and h.session.state is state and len(r.calls) == calls
    result = r.finish(committed(path))
    child = h.session.state.pending
    assert not h.receive(result) and h.session.state.pending is child
    r.finish(committed(path))
    count = len(r.calls)
    assert not h.receive(result) and len(r.calls) == count


@pytest.mark.parametrize("mode", ["rejected", "accepted_then_raises", "synchronous"])
def test_submission_failure_or_synchronous_completion(missing, mode):
    h, r, path, _, p = missing
    submit = r.submit
    def custom(request, cancellation, callback):
        if request.operation is not Operation.INITIALIZE:
            return submit(request, cancellation, callback)
        if mode == "rejected":
            raise SubmissionRejected("submission_failed")
        submit(request, cancellation, callback)
        if mode == "accepted_then_raises":
            raise RuntimeError("after acceptance")
        callback(StoreResult(request, Outcome.COMMITTED, committed(path)))
    r.submit = custom
    if mode == "accepted_then_raises":
        with pytest.raises(RuntimeError, match="after acceptance"):
            initialize(h, p.intent_id)
        assert h.session.state.pending is not None and h.session.state.cancellation_requested
        result = r.finish(committed(path))
        assert h.initialization_observation.result is result
        assert h.session.state.pending is None
    else:
        initialize(h, p.intent_id)
        if mode == "synchronous":
            assert h.session.state.pending.operation is Operation.LOAD
            r.finish(committed(path))
            assert h.candidate_preview.eligible
        else:
            assert h.session.state.pending is None
            assert h.initialization_observation.failure.code == "submission_failed"
    assert not h.close_preflight().admitting


@pytest.mark.parametrize("action", ["cancel", "close", "input", "load_failure"])
def test_handoff_failure_keeps_created_evidence(missing, action):
    h, r, path, current, p = missing
    identity = initialize(h, p.intent_id)
    fired = []
    def notify():
        if fired or h.initialization_observation.candidate_id is None:
            return
        fired.append(True)
        if action == "cancel":
            h.cancel_library_initialization(identity)
        elif action == "close":
            assert not h.request_close()
        elif action == "input":
            h.controller.set_template_text("new owner {title}")
    h.changed.connect(notify)
    try:
        result = r.finish(committed(path))
        if action == "load_failure":
            r.finish(code="permission_denied")
    finally:
        h.changed.disconnect(notify)
    assert h.initialization_observation.result is result
    assert h.initialization_observation.phase is InitializationPhase.CREATED_INCOMPLETE
    assert h.session.state.pending is None and not h.candidate_preview.eligible
    assert h.controller.naming_configuration is None and h.session.state.binding_draft is None


def native_missing(qtbot, tmp_path, *, runner=None, library_path=None):
    h = NamingApplicationHost(ApplicationController(), binding_path=tmp_path / "binding.json", runner=runner)
    h.controller.set_template_text("working {title}")
    h.start()
    qtbot.waitUntil(lambda: h.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    path = library_path or tmp_path / "new-library.json"
    h.request_candidate_preview(path)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    assert isinstance(h.candidate_preview.result.observation, MissingNamingLibrary)
    return h, path


@pytest.mark.parametrize("action", ["adopt", "later", "cancel", "binding_conflict"])
def test_native_creation_connection_restart(qtbot, tmp_path, action):
    from music_renamer_gui.naming_binding import NamingBindingStore, NamingBindingError
    from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner
    from music_renamer_gui.settings import ExtractionRuleConfig
    from datetime import datetime, timezone
    from music_renamer_core import ExecutionResult, RenamePlan, TransactionOutcome
    class Conflict(NamingBindingStore):
        def save(self, *args, **kwargs):
            raise NamingBindingError("stale_binding", "save", self.path)
    runner = ThreadPoolStoreRunner(binding_factory=Conflict) if action == "binding_conflict" else None
    h, path = native_missing(qtbot, tmp_path, runner=runner)
    # Set local Extraction before capturing a fresh Missing Preview checkpoint.
    h.controller.set_extraction_rules(ExtractionRuleConfig(True, False))
    h.request_candidate_preview(path)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    c = h.controller
    plan = RenamePlan(())
    now = datetime.now(timezone.utc)
    execution = ExecutionResult(uuid4(), plan.plan_id, now, now, TransactionOutcome.SUCCEEDED, ())
    c.record_execution_result(execution)  # Model evidence only; no Executor/Undo call.
    undo, extraction = c.undo_executor, c.extraction_rules
    local = tmp_path / "local-settings.json"
    local.write_bytes(b"untouched local settings")
    before = values(c)
    old = h.candidate_preview.intent_id
    initialize(h, old)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    assert h.initialization_observation.phase is InitializationPhase.READY
    view = h.candidate_preview
    assert view.eligible and view.intent_id != old
    loaded = NamingLibraryStore(path).load()
    assert view.loaded == loaded and loaded.library == NamingLibrary()
    assert values(c) == before and not h.session.binding_path.exists()
    raw = path.read_bytes()
    h.request_library_connection(view.intent_id, "builtin.music-renamer")
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    assert path.read_bytes() == raw and local.read_bytes() == b"untouched local settings"
    if action == "binding_conflict":
        assert h.connection_observation.failure.code == "stale_binding"
        assert not h.session.binding_path.exists() and h.controller.naming_configuration is None
        assert h.request_close()
        return
    review = h.connection_observation
    assert review.committed_save.outcome is Outcome.COMMITTED and review.review_result is not None
    assert c.naming_configuration is None and not c.naming_ready
    binding_raw = h.session.binding_path.read_bytes()
    if action == "cancel":
        h.cancel_library_connection(review.connection_id)
    else:
        h.adopt_library_connection(review.review_id, confirm_replace_working_configuration=(action == "adopt"))
    assert (c.naming_readiness is NamingReadiness.SHARED_READY) == (action == "adopt")
    assert c.undoable_execution is execution and c.undo_executor is undo and c.extraction_rules == extraction
    assert path.read_bytes() == raw and h.session.binding_path.read_bytes() == binding_raw
    assert h.request_close()
    restarted = NamingApplicationHost(ApplicationController(), binding_path=h.session.binding_path)
    restarted.start()
    qtbot.waitUntil(lambda: restarted.controller.naming_readiness is not NamingReadiness.PENDING)
    assert restarted.controller.naming_readiness is NamingReadiness.SHARED_READY
    assert restarted.controller.naming_configuration.binding.binding.selected_template_id == "builtin.music-renamer"
    assert path.read_bytes() == raw and h.session.binding_path.read_bytes() == binding_raw
    assert restarted.request_close()


@pytest.mark.parametrize("existing", ["valid", "corrupt"])
def test_native_concurrent_external_creation_never_overwrites(qtbot, tmp_path, existing):
    h, path = native_missing(qtbot, tmp_path)
    if existing == "valid":
        NamingLibraryStore(path).initialize(NamingLibrary().add_template(TemplateDefinition("custom.external", "External", "{title}")))
    else:
        path.write_bytes(b"{corrupt external document")
    raw, before = path.read_bytes(), values(h.controller)
    initialize(h, h.candidate_preview.intent_id)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    view = h.initialization_observation
    assert view.result.outcome is Outcome.NOT_COMMITTED and view.failure.code == "already_exists"
    assert path.read_bytes() == raw and values(h.controller) == before
    assert not h.session.binding_path.exists() and h.session.state.library_draft is not None
    assert h.request_close()


def test_native_two_creators_barrier_only_one_commit(qtbot, tmp_path):
    from threading import Barrier
    from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner
    barrier = Barrier(2)
    class Together(NamingLibraryStore):
        def initialize(self, *args, **kwargs):
            barrier.wait(timeout=5)
            return super().initialize(*args, **kwargs)
    path = tmp_path / "shared.json"
    hosts = [native_missing(qtbot, tmp_path / str(i), library_path=path,
             runner=ThreadPoolStoreRunner(library_factory=Together))[0] for i in range(2)]
    for h in hosts:
        initialize(h, h.candidate_preview.intent_id)
    qtbot.waitUntil(lambda: all(h.session.state.pending is None for h in hosts), timeout=10000)
    results = [h.initialization_observation.result for h in hosts]
    assert sorted(r.outcome.value for r in results) == sorted([Outcome.COMMITTED.value, Outcome.NOT_COMMITTED.value])
    loser = next(h for h in hosts if h.initialization_observation.result.outcome is Outcome.NOT_COMMITTED)
    winner = next(h for h in hosts if h is not loser)
    assert loser.initialization_observation.failure.code == "already_exists"
    assert winner.candidate_preview.eligible and NamingLibraryStore(path).load().library == NamingLibrary()
    for h in hosts:
        assert not h.session.binding_path.exists() and h.controller.naming_configuration is None
        assert h.request_close()


def test_native_publication_verification_unknown_is_not_commit_proof(qtbot, tmp_path):
    from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner
    class Unverified(NamingLibraryStore):
        published = False
        def _publish(self, *args, **kwargs):
            super()._publish(*args, **kwargs)
            self.published = True
        def _read(self, *args, **kwargs):
            if self.published:
                raise OSError("injected post-publication verification failure")
            return super()._read(*args, **kwargs)
    h, path = native_missing(qtbot, tmp_path, runner=ThreadPoolStoreRunner(library_factory=Unverified))
    initialize(h, h.candidate_preview.intent_id)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    result = h.initialization_observation.result
    assert result.outcome is Outcome.UNKNOWN and result.failure.code == "commit_outcome_unknown"
    assert result.failure.operation == "verify" and h.session.state.reconciliations[0].result is result
    assert h.initialization_observation.candidate_id is None and not h.candidate_preview.eligible
    assert h.session.state.library_draft is not None and not h.session.binding_path.exists()
    raw = path.read_bytes()
    assert NamingLibraryStore(path).load().library == NamingLibrary()
    assert result.outcome is Outcome.UNKNOWN and path.read_bytes() == raw
    assert h.request_close()


@pytest.mark.parametrize("state_kind", ["unread", "unavailable", "shared"])
def test_binding_not_legacy_cannot_initialize(ready, state_kind):
    from music_renamer_gui.naming_binding import NamingMode
    h, r, loaded, _ = ready
    if state_kind == "unread":
        h.session = NamingSession(Runner(), binding_path=h.session.binding_path)
    else:
        h.session.load_binding()
        if state_kind == "unavailable":
            r.finish(code="permission_denied")
        else:
            r.finish(LoadedNamingBinding(NamingBinding(NamingMode.SHARED, str(loaded.token.path), "custom.one"),
                BindingToken(h.session.binding_path, "f" * 64)))
    state, before, calls = h.session.state, dict(vars(h.controller)), len(r.calls)
    with pytest.raises(NamingSessionError):
        initialize(h, h.candidate_preview.intent_id)
    assert h.session.state is state and vars(h.controller) == before and len(r.calls) == calls


@pytest.mark.parametrize("busy", list(BusyTask)[1:])
def test_media_busy_denies_initialization(missing, busy):
    h, r, _, _, p = missing
    previous = h.controller.busy_task
    h.controller.busy_task = busy
    state, calls = h.session.state, len(r.calls)
    try:
        with pytest.raises(NamingSessionError):
            initialize(h, p.intent_id)
        assert h.session.state is state and len(r.calls) == calls
    finally:
        h.controller.busy_task = previous


def test_wrong_thread_rejects_before_callback_or_mutation(missing):
    from threading import Thread
    h, r, _, current, p = missing
    state, calls, errors = h.session.state, len(r.calls), []
    current[0] = lambda: pytest.fail("wrong-thread owner callback")
    def attempt():
        try:
            initialize(h, p.intent_id)
        except NamingSessionError as error:
            errors.append(error.code)
    worker = Thread(target=attempt)
    worker.start()
    worker.join(timeout=2)
    current[0] = lambda: True
    assert not worker.is_alive() and errors == ["wrong_thread"]
    assert h.session.state is state and len(r.calls) == calls


def test_close_reservation_cancels_admission_without_write(missing):
    h, r, _, current, p = missing
    calls, state = len(r.calls), h.session.state
    fired = []
    def owner():
        if not fired:
            fired.append(True)
            # Coordinator sees admission, vetoes, and cancels only this intent.
            assert not commit_naming_close(h.close_preflight())
        return True
    current[0] = owner
    with pytest.raises(NamingSessionError):
        initialize(h, p.intent_id)
    current[0] = lambda: True
    assert len(r.calls) == calls and h.session.state is state
    assert not h.close_preflight().admitting


@pytest.mark.parametrize("moment", ["admission", "terminal", "candidate_terminal"])
def test_qobject_destruction_never_publishes_preview_or_loses_terminal(qapp, tmp_path, moment):
    from shiboken6 import delete, isValid
    r, current = Runner(), [lambda: True]
    c = ApplicationController()
    h = NamingApplicationHost(c, binding_path=tmp_path / "binding.json", runner=r,
        owner_current=lambda: current[0]())
    h.start()
    r.finish(MissingNamingBinding(h.session.binding_path))
    path = tmp_path / "new.json"
    h.request_candidate_preview(path)
    r.finish(MissingNamingLibrary(path))
    preview_id, before = h.candidate_preview.intent_id, dict(vars(c))
    def destroy():
        current[0] = lambda: True
        delete(h)
        return True
    if moment == "admission":
        current[0] = destroy
        with pytest.raises(NamingSessionError):
            initialize(h, preview_id)
        assert h.session.state.library_draft is None
    else:
        initialize(h, preview_id)
        if moment == "terminal":
            current[0] = destroy
            result = r.finish(committed(path))
            assert h.initialization_observation.result is result
        else:
            created = r.finish(committed(path))
            current[0] = destroy
            result = r.finish(committed(path))
            assert h.initialization_observation.result is created
        assert h.session.state.outcomes[-1] is result and h.session.state.pending is None
        assert h.initialization_observation.phase is InitializationPhase.CREATED_INCOMPLETE
    assert not isValid(h) and vars(c) == before


@pytest.mark.parametrize("moment", ["handoff_admission", "candidate_terminal"])
def test_handoff_owner_exception_retains_creation_without_permanent_busy(missing, moment):
    h, r, path, current, p = missing
    initialize(h, p.intent_id)
    if moment == "candidate_terminal":
        created = r.finish(committed(path))
        current[0] = lambda: (_ for _ in ()).throw(RuntimeError("child owner"))
        with pytest.raises(RuntimeError, match="child owner"):
            r.finish(committed(path))
    else:
        def notify():
            if h.initialization_observation.phase is InitializationPhase.HANDOFF:
                current[0] = lambda: (_ for _ in ()).throw(RuntimeError("handoff owner"))
        h.changed.connect(notify)
        try:
            with pytest.raises(RuntimeError, match="handoff owner"):
                r.finish(committed(path))
        finally:
            h.changed.disconnect(notify)
        created = h.initialization_observation.result
    current[0] = lambda: True
    assert created.outcome is Outcome.COMMITTED and h.initialization_observation.result is created
    assert h.initialization_observation.phase is InitializationPhase.CREATED_INCOMPLETE
    assert h.session.state.pending is None and not h.close_preflight().admitting


@pytest.mark.parametrize("replacement", ["session", "controller"])
@pytest.mark.parametrize("moment", ["admission", "terminal"])
def test_owner_replacement_never_recaptures_authorization(missing, replacement, moment):
    h, r, path, current, p = missing
    old_session, old_controller = h.session, h.controller
    if moment == "terminal":
        initialize(h, p.intent_id)
    calls, saved = len(r.calls), []
    def replace_owner():
        current[0] = lambda: True
        if replacement == "session":
            h.session = NamingSession(Runner(), binding_path=old_session.binding_path)
            saved.append(h.session.state)
        else:
            h.controller = ApplicationController()
            h.controller.set_template_text("replacement {title}")
            saved.append(dict(vars(h.controller)))
        return True
    current[0] = replace_owner
    if moment == "admission":
        with pytest.raises(NamingSessionError):
            initialize(h, p.intent_id)
        assert old_session.state.library_draft is None
    else:
        result = r.finish(committed(path))
        assert old_session.state.outcomes[-1] is result and old_session.state.pending is None
        assert h.initialization_observation.result is result
        assert h.initialization_observation.phase is InitializationPhase.CREATED_INCOMPLETE
    assert len(r.calls) == calls
    if replacement == "session":
        assert h.session.state is saved[0]
    else:
        assert vars(h.controller) == saved[0]
    assert old_controller.naming_configuration is None


def test_cancel_initialization_cannot_cancel_later_binding_save(missing):
    h, r, path, _, p = missing
    identity = initialize(h, p.intent_id)
    r.finish(committed(path))
    r.finish(committed(path))
    h.request_library_connection(h.candidate_preview.intent_id, "builtin.music-renamer")
    pending = h.session.state.pending
    h.cancel_library_initialization(identity)
    assert h.session.state.pending is pending and not h.session.state.cancellation_requested
    r.finish()
    r.finish(committed(path))
    assert h.connection_observation.review_result is not None
    assert h.controller.naming_configuration is None

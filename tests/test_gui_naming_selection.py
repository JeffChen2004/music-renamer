"""Explicit Host selection, real Session ownership and isolated Store integration."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from music_renamer_core import (
    ArtistAliasRule, ExecutionResult, PreflightResult, RenamePlan, RenamePlanItem,
    RenameStatus, TransactionOutcome,
)
from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
)
from music_renamer_gui.controller import (
    ApplicationController, BusyTask, NamingReadiness, PreflightDisposition,
)
from music_renamer_gui.naming_application import NamingApplicationHost, SelectionPhase
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, NamingBinding, NamingBindingStore, NamingMode,
)
from music_renamer_gui.naming_session import (
    NamingSessionError, Operation, Outcome, Resource, StoreFailure, StoreResult, SubmissionRejected,
)
from music_renamer_gui.settings import ExtractionRuleConfig
from music_renamer_gui.workers import PreflightWorkerResult


class Runner:
    def __init__(self):
        self.calls = []
        self.reject = False

    def submit(self, request, cancel, callback):
        if self.reject:
            raise SubmissionRejected("submission_failed")
        self.calls.append((request, cancel, callback))

    def finish(self, observation=None, *, code=None, outcome=None, index=-1):
        request, _, callback = self.calls[index]
        if outcome is None:
            outcome = Outcome.READ_ONLY if request.operation is Operation.LOAD else (
                Outcome.NOT_COMMITTED if code else Outcome.COMMITTED)
        if not code and observation is None:
            observation = LoadedNamingBinding(request.candidate, BindingToken(request.path, "c" * 64))
        result = StoreResult(request, outcome, observation,
                             StoreFailure(code, request.operation.value, request.path) if code else None)
        callback(result)
        return result


def sources(tmp_path):
    lib = NamingLibrary(templates=(
        TemplateDefinition("custom.one", "One", "{title}"),
        TemplateDefinition("custom.two", "Two", "【{artist}】 {title}")),
        artist_aliases=(ArtistAliasRule("Raw", "Artist"),))
    return (LoadedNamingBinding(NamingBinding(NamingMode.SHARED, str(tmp_path / "library.json"),
        "custom.one"), BindingToken(tmp_path / "binding.json", "a" * 64)),
        LoadedNamingLibrary(lib, LibraryToken(tmp_path / "library.json", 0, "b" * 64)))


@pytest.fixture
def ready(qtbot, tmp_path):
    binding, library = sources(tmp_path)
    runner = Runner()
    current = [True]
    host = NamingApplicationHost(ApplicationController(extraction_rules=ExtractionRuleConfig(True, False)),
        binding_path=binding.token.path, runner=runner, owner_current=lambda: current[0])
    host.start()
    runner.finish(binding)
    runner.finish(library)
    yield host, runner, library, current
    assert host.session.state.pending is None
    host.request_close()


def seed_plan_and_undo(controller, tmp_path):
    controller.select_folder(tmp_path)
    plan = RenamePlan((RenamePlanItem(source_path=tmp_path / "a.opus",
        destination_path=tmp_path / "b.opus", metadata=None, status=RenameStatus.READY),))
    assert controller.accept_plan(plan, revision=controller.input_revision,
                                  naming_generation=controller.naming_generation)
    now = datetime.now(timezone.utc)
    execution = ExecutionResult(uuid4(), plan.plan_id, now, now, TransactionOutcome.SUCCEEDED, ())
    controller.record_execution_result(execution)
    return plan, execution


def test_selection_save_reload_then_atomic_activation(ready, tmp_path):
    host, runner, library, _ = ready
    c = host.controller
    plan, undo = seed_plan_and_undo(c, tmp_path)
    old_config, revision, generation = c.naming_configuration, c.input_revision, c.naming_generation
    old_binding = host.session.state.binding
    identity = host.request_template_selection("custom.two")
    view = host.selection_observation
    assert view.intent_id == identity and view.phase is SelectionPhase.SAVING
    assert (view.persisted_selected_id, view.candidate_id, view.active_selected_id) == (
        "custom.one", "custom.two", "custom.one")
    assert runner.calls[-1][0].expected == old_binding.token
    assert c.naming_readiness is NamingReadiness.PENDING and c.active_plan is None
    assert c.input_revision == revision and c.naming_generation == generation + 1
    assert c.undoable_execution is undo
    assert c.begin_scan() is None and c.begin_preflight() is None
    assert c.begin_execution(uuid4(), allow_warnings=False) is None
    committed = runner.finish()
    view = host.selection_observation
    assert view.phase is SelectionPhase.RELOADING_LIBRARY and view.committed_save is committed
    assert (view.persisted_selected_id, view.active_selected_id) == ("custom.two", "custom.one")
    assert c.naming_configuration is old_config
    assert runner.calls[-1][0].operation is Operation.LOAD
    assert runner.calls[-1][0].resource is Resource.LIBRARY
    updated = LoadedNamingLibrary(replace(library.library, revision=1,
        artist_aliases=(ArtistAliasRule("Raw", "New Artist"),)),
        LibraryToken(library.token.path, 1, "d" * 64))
    runner.finish(updated)
    assert c.naming_readiness is NamingReadiness.SHARED_READY
    assert c.template_text == "【{artist}】 {title}"
    assert c.artist_alias_rules == updated.library.artist_aliases
    assert c.extraction_rules == ExtractionRuleConfig(True, False)
    assert c.input_revision == revision + 1 and c.naming_generation == generation + 2
    assert c.undoable_execution is undo and c.active_plan is None and c.latest_preflight is None
    assert host.selection_observation.phase is SelectionPhase.ACTIVATED
    assert host.selection_observation.active_selected_id == "custom.two"
    assert sum(x[0].operation is Operation.SAVE for x in runner.calls) == 1
    assert not c.accept_plan(plan, revision=revision, naming_generation=generation)


@pytest.mark.parametrize("template_id", [None, "", "illegal id", "custom.missing"])
def test_invalid_candidate_has_no_partial_transition(ready, template_id, tmp_path):
    host, runner, _, _ = ready
    seed_plan_and_undo(host.controller, tmp_path)
    before, session = dict(vars(host.controller)), host.session.state
    calls = len(runner.calls)
    with pytest.raises(ValueError):
        host.request_template_selection(template_id)
    assert vars(host.controller) == before and host.session.state == session
    assert len(runner.calls) == calls and host.selection_observation.intent_id is None


@pytest.mark.parametrize("busy", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_busy_precondition_is_nonmutating(ready, busy):
    host, runner, _, _ = ready
    host.controller.set_busy_task(busy)
    before, session = dict(vars(host.controller)), host.session.state
    with pytest.raises(NamingSessionError, match="media_busy"):
        host.request_template_selection("custom.two")
    assert vars(host.controller) == before and host.session.state == session and len(runner.calls) == 2
    host.controller.set_busy_task(BusyTask.NONE)


def test_dirty_text_rejected_without_discard(ready):
    host, runner, _, _ = ready
    host.controller.set_template_text("working {title}")
    before = dict(vars(host.controller))
    with pytest.raises(NamingSessionError, match="dirty_working_text"):
        host.request_template_selection("custom.two")
    assert vars(host.controller) == before and len(runner.calls) == 2


@pytest.mark.parametrize("operation", ["select", "reload", "adopt"])
def test_selection_api_rejects_foreign_thread_before_mutation(ready, operation):
    from threading import Thread

    host, runner, _, _ = ready
    before, state = dict(vars(host.controller)), host.session.state
    errors = []

    def call():
        try:
            if operation == "select":
                host.request_template_selection("custom.two")
            elif operation == "reload":
                host.reload_selection_sources()
            else:
                host.adopt_selection_sources(uuid4())
        except NamingSessionError as error:
            errors.append(error.code)

    thread = Thread(target=call)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive() and errors == ["wrong_thread"]
    assert vars(host.controller) == before and host.session.state == state
    assert len(runner.calls) == 2 and host.selection_observation.intent_id is None


@pytest.mark.parametrize("code,outcome", [
    ("stale_binding", Outcome.NOT_COMMITTED), ("commit_outcome_unknown", Outcome.UNKNOWN),
    ("cancelled_before_commit", Outcome.NOT_COMMITTED), ("permission_denied", Outcome.NOT_COMMITTED)])
def test_failed_save_preserves_candidate_base_and_never_reloads(ready, code, outcome):
    host, runner, _, _ = ready
    host.request_template_selection("custom.two")
    draft = host.session.state.binding_draft
    result = runner.finish(code=code, outcome=outcome)
    view = host.selection_observation
    assert view.phase is SelectionPhase.BLOCKED and view.failure is result.failure
    assert view.committed_save is None and view.persisted_selected_id == "custom.one"
    assert view.active_selected_id == "custom.one" and view.candidate_id == "custom.two"
    assert host.session.state.binding_draft is draft and len(runner.calls) == 3
    assert host.controller.naming_readiness is NamingReadiness.BLOCKED
    assert bool(view.unresolved) == (code in ("stale_binding", "commit_outcome_unknown"))
    with pytest.raises(NamingSessionError):
        host.request_template_selection("custom.two")
    assert len(runner.calls) == 3


def test_submission_rejection_is_recorded_without_pending(ready):
    host, runner, _, _ = ready
    runner.reject = True
    host.request_template_selection("custom.two")
    view = host.selection_observation
    assert view.phase is SelectionPhase.BLOCKED and view.failure.code == "submission_failed"
    assert view.pending is None and view.committed_save is None and view.candidate_id == "custom.two"
    assert host.session.state.outcomes[-1].outcome is Outcome.NOT_COMMITTED
    assert len(runner.calls) == 2


@pytest.mark.parametrize("operation", ["select", "reload"])
def test_reentrant_close_during_admission_never_submits_after_close(ready, operation):
    host, runner, _, _ = ready
    closes = []

    def close_on_admission():
        if not closes:
            # Append a sentinel before calling close: a close notification can
            # itself synchronously reenter this signal handler.
            closes.append(None)
            closes[0] = host.request_close()

    host.changed.connect(close_on_admission)
    if operation == "select":
        host.request_template_selection("custom.two")
    else:
        host.reload_selection_sources()
    host.changed.disconnect(close_on_admission)
    assert closes == [False]
    assert len(runner.calls) == 2  # Admission cancellation needs no Store IO.
    assert host.session.state.pending is None
    assert host.selection_observation.failure.code == "selection_cancelled"
    assert host.controller.naming_readiness is NamingReadiness.BLOCKED
    assert host.request_close()
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        host.request_template_selection("custom.two")
    assert len(runner.calls) == 2


@pytest.mark.parametrize("invalidate", ["generation", "revision", "owner", "session"])
def test_reentrant_invalidation_before_dispatch_has_no_io_or_new_state_mutation(ready, invalidate):
    host, runner, _, current = ready
    changed_state = []

    def supersede():
        if changed_state:
            return
        if invalidate == "generation":
            host.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new source")
        elif invalidate == "revision":
            host.controller.set_template_text("new {title}")
        elif invalidate == "owner":
            current[0] = False
        else:
            host.session.discard_draft(Resource.LIBRARY)
        changed_state.append(dict(vars(host.controller)))

    host.changed.connect(supersede)
    host.request_template_selection("custom.two")
    host.changed.disconnect(supersede)
    assert len(runner.calls) == 2 and host.session.state.pending is None
    assert host.selection_observation.phase is SelectionPhase.OBSOLETE
    assert vars(host.controller) == changed_state[0]
    assert host.request_close()


def test_reentrant_second_intent_is_rejected_during_admission(ready):
    host, runner, library, _ = ready
    errors = []

    def start_review():
        if not errors:
            try:
                host.reload_selection_sources()
            except NamingSessionError as error:
                errors.append(error.code)

    host.changed.connect(start_review)
    identity = host.request_template_selection("custom.two")
    host.changed.disconnect(start_review)
    assert errors == ["busy"] and host.selection_observation.intent_id == identity
    assert len(runner.calls) == 3
    runner.finish()
    runner.finish(library)
    assert host.selection_observation.active_selected_id == "custom.two"


def test_submission_failure_releases_admission_and_allows_close(ready):
    host, runner, _, _ = ready
    runner.reject = True
    host.request_template_selection("custom.two")
    assert host.selection_observation.failure.code == "submission_failed"
    assert host.session.state.pending is None and len(runner.calls) == 2
    assert host.request_close()
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        host.reload_selection_sources()
    assert len(runner.calls) == 2


@pytest.mark.parametrize("outcome", [Outcome.COMMITTED, Outcome.UNKNOWN])
def test_close_during_runner_submission_cancels_pending_without_rewriting_outcome(ready, outcome):
    from weakref import ref

    host, _, _, _ = ready
    closes = []
    owner = ref(host)

    class ClosingRunner(Runner):
        def submit(self, request, cancel, callback):
            super().submit(request, cancel, callback)
            closes.append(owner().request_close())

    runner = ClosingRunner()
    host.runner = runner
    host.request_template_selection("custom.two")
    assert closes == [False] and len(runner.calls) == 1
    assert runner.calls[0][1].is_set() and host.session.state.cancellation_requested
    assert host.session.state.pending == runner.calls[0][0]
    if outcome is Outcome.COMMITTED:
        result = runner.finish()
        assert host.selection_observation.committed_save is result
    else:
        result = runner.finish(code="commit_outcome_unknown", outcome=outcome)
        assert host.selection_observation.unresolved[0].result is result
    assert result.outcome is outcome and host.session.state.outcomes[-1] is result
    assert host.selection_observation.phase is SelectionPhase.BLOCKED
    assert host.session.state.pending is None and len(runner.calls) == 1
    assert host.request_close()
    assert not host.receive(result)  # Duplicate cannot dispatch a successor.
    assert len(runner.calls) == 1
    runner.calls.clear()


def test_cancelled_admission_releases_host_wrapper_and_qobject(qtbot, tmp_path):
    from gc import collect
    from weakref import ref

    binding, library = sources(tmp_path)
    runner = Runner()
    host = NamingApplicationHost(ApplicationController(), binding_path=binding.token.path, runner=runner)
    host.start()
    runner.finish(binding)
    runner.finish(library)
    closes = []

    def close_on_admission():
        closes.append(host.request_close())

    host.changed.connect(close_on_admission)
    host.request_template_selection("custom.two")
    host.changed.disconnect(close_on_admission)
    assert closes == [False, False]  # Admission notice, then cancelled phase.
    assert host.request_close()
    assert len(runner.calls) == 2 and host.session.state.pending is None
    runner.calls.clear()  # Release only delivered harness callbacks.
    reference, destroyed = ref(host), []
    host.destroyed.connect(lambda: destroyed.append(True))
    del close_on_admission
    del host
    collect()
    assert reference() is None and destroyed == [True]


@pytest.mark.parametrize("failure", ["missing", "invalid_document", "permission_denied", "deleted_id"])
def test_committed_save_does_not_imply_activation(ready, failure):
    host, runner, library, _ = ready
    config = host.controller.naming_configuration
    host.request_template_selection("custom.two")
    committed = runner.finish()
    if failure == "missing":
        runner.finish(MissingNamingLibrary(library.token.path))
    elif failure == "deleted_id":
        runner.finish(LoadedNamingLibrary(library.library.delete_template("custom.two"), library.token))
    else:
        runner.finish(code=failure)
    view = host.selection_observation
    assert view.committed_save is committed and view.persisted_selected_id == "custom.two"
    assert view.active_selected_id == "custom.one" and view.phase is SelectionPhase.BLOCKED
    assert host.controller.naming_configuration is config
    assert host.controller.naming_error == "selection_saved_activation_unavailable"
    assert len(runner.calls) == 4


@pytest.mark.parametrize("stage", ["save", "library"])
@pytest.mark.parametrize("supersede", ["controller", "owner", "session", "revision"])
def test_obsolete_owned_result_records_without_new_controller_mutation(ready, stage, supersede):
    host, runner, library, current = ready
    host.request_template_selection("custom.two")
    if stage == "library":
        runner.finish()
    if supersede == "controller":
        host.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new authoritative failure")
    elif supersede == "owner":
        current[0] = False
    elif supersede == "session":
        host.session.discard_draft(Resource.LIBRARY)
    else:
        host.controller.set_template_text("new working {title}")
    before, calls = dict(vars(host.controller)), len(runner.calls)
    result = runner.finish(library) if stage == "library" else runner.finish()
    assert vars(host.controller) == before and len(runner.calls) == calls
    assert host.selection_observation.phase is SelectionPhase.OBSOLETE
    assert host.session.state.outcomes[-1] is result and host.session.state.pending is None
    if stage == "save":
        assert host.selection_observation.committed_save is result


@pytest.mark.parametrize("stage", ["save", "library"])
@pytest.mark.parametrize("committed", [False, True])
def test_close_cancellation_keeps_true_terminal(ready, stage, committed):
    host, runner, library, _ = ready
    host.request_template_selection("custom.two")
    if stage == "library":
        saved = runner.finish()
    assert not host.request_close() and runner.calls[-1][1].is_set()
    if stage == "save":
        result = runner.finish() if committed else runner.finish(code="cancelled_before_commit")
        assert result.outcome is (Outcome.COMMITTED if committed else Outcome.NOT_COMMITTED)
        assert host.selection_observation.committed_save is (result if committed else None)
    else:
        result = runner.finish(library) if committed else runner.finish(code="cancelled_read")
        assert host.selection_observation.committed_save is saved
    assert host.session.state.outcomes[-1] is result
    assert host.selection_observation.phase is SelectionPhase.BLOCKED
    assert host.controller.naming_readiness is NamingReadiness.BLOCKED
    assert len(runner.calls) == (3 if stage == "save" else 4)
    assert host.request_close()


def test_foreign_duplicate_and_second_selection_cannot_clear_successor(ready):
    host, runner, library, _ = ready
    host.request_template_selection("custom.two")
    request = runner.calls[-1][0]
    foreign = replace(request, operation_id=uuid4())
    fake = LoadedNamingBinding(request.candidate, BindingToken(request.path, "c" * 64))
    before = host.session.state
    assert not host.receive(StoreResult(foreign, Outcome.COMMITTED, fake))
    assert host.session.state == before
    with pytest.raises(NamingSessionError, match="busy"):
        host.request_template_selection("custom.one")
    saved = runner.finish()
    pending = host.session.state.pending
    before = dict(vars(host.controller))
    assert not host.receive(saved) and host.session.state.pending is pending
    assert vars(host.controller) == before
    finished = runner.finish(library)
    before = dict(vars(host.controller))
    assert not host.receive(saved) and not host.receive(finished)
    assert vars(host.controller) == before and len(runner.calls) == 4


@pytest.mark.parametrize("code,outcome", [("stale_binding", Outcome.NOT_COMMITTED),
                                         ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_explicit_reconciliation_reads_then_adopts_without_retry(ready, code, outcome):
    host, runner, library, _ = ready
    host.request_template_selection("custom.two")
    failed = runner.finish(code=code, outcome=outcome)
    draft = host.session.state.binding_draft
    identity = host.reload_selection_sources()
    assert runner.calls[-1][0].reconciliation
    assert runner.calls[-1][0].path == failed.request.path
    external = LoadedNamingBinding(replace(draft.binding, selected_template_id="custom.one"),
                                  BindingToken(failed.request.path, "e" * 64))
    runner.finish(external)
    runner.finish(library)
    view = host.selection_observation
    assert view.phase is SelectionPhase.REVIEW_READY and view.committed_save is None
    assert view.candidate_id == "custom.two" and view.persisted_selected_id == "custom.one"
    assert host.session.state.binding_draft is draft
    assert host.controller.naming_readiness is NamingReadiness.PENDING and view.unresolved
    assert failed.outcome is outcome
    host.adopt_selection_sources(identity)
    assert host.controller.naming_readiness is NamingReadiness.SHARED_READY
    assert not host.selection_observation.unresolved
    assert host.session.state.binding_draft.base is external
    assert host.session.state.outcomes[-3] is failed
    assert sum(x[0].operation is Operation.SAVE for x in runner.calls) == 1


def test_media_busy_observation_requires_new_explicit_review(ready):
    host, runner, library, _ = ready
    host.request_template_selection("custom.two")
    runner.finish()
    host.controller.set_busy_task(BusyTask.UNDOING)
    runner.finish(library)
    assert host.selection_observation.failure.code == "media_busy"
    assert host.selection_observation.active_selected_id == "custom.one"
    host.controller.set_busy_task(BusyTask.NONE)
    assert host.controller.naming_readiness is NamingReadiness.BLOCKED
    identity = host.reload_selection_sources()
    runner.finish(host.session.state.binding)
    runner.finish(library)
    host.adopt_selection_sources(identity)
    assert host.selection_observation.active_selected_id == "custom.two"
    assert sum(x[0].operation is Operation.SAVE for x in runner.calls) == 1


def test_review_is_not_automatic_adoption_and_stale_consent_rejected(ready):
    host, runner, library, _ = ready
    identity = host.reload_selection_sources()
    runner.finish(host.session.state.binding)
    runner.finish(library)
    with pytest.raises(FrozenInstanceError):
        host.selection_observation.candidate_id = "custom.two"
    before = dict(vars(host.controller))
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        host.adopt_selection_sources(uuid4())
    assert vars(host.controller) == before
    host.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new owner")
    before = dict(vars(host.controller))
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        host.adopt_selection_sources(identity)
    assert vars(host.controller) == before


def test_selection_clears_preflight_and_keeps_undo(ready, tmp_path):
    host, runner, library, _ = ready
    plan, undo = seed_plan_and_undo(host.controller, tmp_path)
    request = host.controller.begin_preflight()
    result = PreflightWorkerResult(request.task_id, request.revision, plan.plan_id,
        PreflightResult(plan.plan_id, datetime.now(timezone.utc), ()))
    assert host.controller.finish_preflight(result) is PreflightDisposition.READY
    assert host.controller.cancel_preflight_confirmation(request.task_id)
    host.request_template_selection("custom.two")
    assert host.controller.latest_preflight is None and host.controller.undoable_execution is undo
    runner.finish()
    runner.finish(library)
    assert host.controller.undoable_execution is undo


def test_legacy_has_no_selection_or_implicit_shared_io(qtbot, tmp_path):
    runner = Runner()
    host = NamingApplicationHost(ApplicationController(), binding_path=tmp_path / "binding.json", runner=runner)
    before = dict(vars(host.controller))
    with pytest.raises(NamingSessionError, match="shared_configuration_required"):
        host.request_template_selection("custom.two")
    assert not runner.calls and vars(host.controller) == before and not list(tmp_path.iterdir())


def test_native_selection_and_restart(qtbot, tmp_path):
    binding, library = sources(tmp_path)
    NamingLibraryStore(library.token.path).initialize(library.library)
    store = NamingBindingStore(binding.token.path)
    store.save(binding.binding, store.load())
    library_bytes = library.token.path.read_bytes()
    host = NamingApplicationHost(ApplicationController(), binding_path=store.path)
    host.start()
    qtbot.waitUntil(lambda: host.controller.naming_ready, timeout=15000)
    host.request_template_selection("custom.two")
    qtbot.waitUntil(lambda: host.session.state.pending is None, timeout=15000)
    assert host.selection_observation.phase is SelectionPhase.ACTIVATED
    assert store.load().binding.selected_template_id == "custom.two"
    assert library.token.path.read_bytes() == library_bytes
    assert host.request_close()
    restarted = NamingApplicationHost(ApplicationController(), binding_path=store.path)
    restarted.start()
    qtbot.waitUntil(lambda: restarted.controller.naming_ready, timeout=15000)
    assert restarted.controller.template_text == "【{artist}】 {title}"
    assert restarted.selection_observation.persisted_selected_id == "custom.two"
    assert restarted.selection_observation.active_selected_id == "custom.two"
    assert restarted.request_close()


@pytest.mark.parametrize("change", ["legacy", "path", "missing_id"])
def test_review_rejects_external_mode_path_or_missing_id(ready, change, tmp_path):
    host, runner, library, _ = ready
    host.reload_selection_sources()
    binding = host.session.state.binding
    if change == "legacy":
        external = NamingBinding()
    elif change == "path":
        external = replace(binding.binding, library_path=str(tmp_path / "other.json"))
    else:
        external = replace(binding.binding, selected_template_id="custom.absent")
    runner.finish(LoadedNamingBinding(external, BindingToken(binding.token.path, "e" * 64)))
    if change == "missing_id":
        runner.finish(library)
    assert host.selection_observation.phase is SelectionPhase.BLOCKED
    assert host.selection_observation.active_selected_id == "custom.one"
    assert host.controller.naming_readiness is NamingReadiness.BLOCKED
    assert len(runner.calls) == (4 if change == "missing_id" else 3)


def test_late_old_intent_cannot_clear_new_selection(ready):
    host, runner, library, _ = ready
    first = host.request_template_selection("custom.two")
    old_save = runner.finish()
    old_load = runner.finish(library)
    second = host.request_template_selection("custom.one")
    assert first != second
    pending, before = host.session.state.pending, dict(vars(host.controller))
    assert not host.receive(old_save) and not host.receive(old_load)
    assert host.session.state.pending is pending and vars(host.controller) == before
    runner.finish()
    runner.finish(library)
    assert host.selection_observation.active_selected_id == "custom.one"


def test_dirty_binding_candidate_is_not_silently_rebased(ready):
    host, runner, _, _ = ready
    binding = host.session.state.binding
    host.session.set_binding_draft(replace(binding.binding, selected_template_id="custom.two"))
    before = host.session.state
    with pytest.raises(NamingSessionError, match="binding_draft_unresolved"):
        host.request_template_selection("custom.one")
    assert host.session.state == before and len(runner.calls) == 2


def test_review_draft_generation_change_rejects_adoption(ready):
    host, runner, library, _ = ready
    identity = host.reload_selection_sources()
    runner.finish(host.session.state.binding)
    runner.finish(library)
    host.session.set_library_draft(library.library)
    before = dict(vars(host.controller))
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        host.adopt_selection_sources(identity)
    assert vars(host.controller) == before


def test_close_after_commit_before_library_delivery_preserves_save(ready):
    host, runner, _, _ = ready
    host.request_template_selection("custom.two")
    committed = runner.finish()
    assert not host.request_close()
    runner.finish(code="cancelled_read")
    assert host.selection_observation.committed_save is committed
    assert host.selection_observation.persisted_selected_id == "custom.two"
    assert host.selection_observation.active_selected_id == "custom.one"
    assert host.controller.naming_error == "selection_saved_activation_unavailable"
    assert sum(x[0].operation is Operation.SAVE for x in runner.calls) == 1


def test_native_two_hosts_use_cas_and_do_not_rebase_loser(qtbot, tmp_path):
    from music_renamer_gui.naming_store_runner import execute_store_request
    binding, library = sources(tmp_path)
    NamingLibraryStore(library.token.path).initialize(library.library)
    store = NamingBindingStore(binding.token.path)
    store.save(binding.binding, store.load())

    class NativeRunner(Runner):
        def complete(self):
            request, cancel, callback = self.calls[-1]
            result = execute_store_request(request, cancel)
            callback(result)
            return result

    owners = []
    for _ in range(2):
        runner = NativeRunner()
        host = NamingApplicationHost(ApplicationController(), binding_path=store.path, runner=runner)
        host.start()
        runner.complete()
        runner.complete()
        owners.append((host, runner))
    winner, first = owners[0]
    loser, second = owners[1]
    winner.request_template_selection("custom.two")
    loser.request_template_selection("custom.two")
    old_draft = loser.session.state.binding_draft
    assert first.complete().outcome is Outcome.COMMITTED
    first.complete()
    result = second.complete()
    assert result.outcome is Outcome.NOT_COMMITTED and result.failure.code == "stale_binding"
    assert loser.session.state.binding_draft is old_draft
    assert loser.selection_observation.active_selected_id == "custom.one"
    assert store.load().binding.selected_template_id == "custom.two"
    assert len(second.calls) == 3
    for host, _ in owners:
        assert host.request_close()

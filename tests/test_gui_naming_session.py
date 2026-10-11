"""Pure coordinator tests: no Qt, IO, APPDATA or controller activation."""

from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest

from music_renamer_core.naming_library import NamingLibrary, NamingLibraryError, TemplateDefinition
from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary, MissingNamingLibrary
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, MissingNamingBinding, NamingBinding, NamingMode,
)
from music_renamer_gui.naming_session import (
    BindingDraft, ErrorDetail, LibraryDraft, NamingSession, NamingSessionError, Operation,
    Outcome, Reconciliation, Resource, SessionState, StoreFailure, StoreRequest,
    StoreResult, SubmissionRejected, Unavailable,
)


class ManualRunner:
    def __init__(self):
        self.calls = []

    def submit(self, request, cancellation, callback):
        self.calls.append((request, cancellation, callback))

    def finish(self, result):
        return self.calls[-1][2](result)


@pytest.fixture
def setup(tmp_path):
    runner = ManualRunner()
    session = NamingSession(runner, binding_path=tmp_path / "binding.json")
    session.set_binding_draft(NamingBinding(NamingMode.SHARED, str(tmp_path / "library.json"), "builtin.music-renamer"))
    return session, runner


def loaded(path, revision=0):
    return LoadedNamingLibrary(NamingLibrary(revision=revision), LibraryToken(path, revision, "0" * 64))


def seed(session, runner):
    request = session.load_library()
    observation = loaded(request.path)
    runner.finish(StoreResult(request, Outcome.READ_ONLY, observation))
    session.set_library_draft(observation.library.add_template(TemplateDefinition("custom.one", "新格式", "【{artist}】 {title}")))
    return observation


def failure(request, code, outcome=Outcome.NOT_COMMITTED):
    return StoreResult(request, outcome, failure=StoreFailure(code, request.operation.value, request.path))


def raises(code, action):
    with pytest.raises(NamingSessionError) as caught:
        action()
    assert caught.value.code == code


def test_constructor_pure_and_no_implicit_operation(tmp_path):
    runner = ManualRunner()
    session = NamingSession(runner, binding_path=tmp_path / "absent" / "binding.json")
    assert not runner.calls and session.state.pending is None
    assert session.state.library is None and session.state.binding is None
    assert list(tmp_path.iterdir()) == []


def test_missing_and_unavailable_are_not_default_library(setup):
    session, runner = setup
    request = session.load_library()
    runner.finish(StoreResult(request, Outcome.READ_ONLY, MissingNamingLibrary(request.path)))
    assert isinstance(session.state.library, MissingNamingLibrary)
    assert session.state.library_draft is None
    request = session.reload(Resource.LIBRARY)
    runner.finish(failure(request, "invalid_document", Outcome.READ_ONLY))
    assert isinstance(session.state.library, Unavailable)
    assert session.state.library.failure.code == "invalid_document"
    raises("load_required", lambda: session.set_library_draft(NamingLibrary()))
    assert len(runner.calls) == 2  # No init, save or fallback.


def test_explicit_init_and_store_revision_is_not_caller_incremented(setup):
    session, runner = setup
    request = session.load_library()
    runner.finish(StoreResult(request, Outcome.READ_ONLY, MissingNamingLibrary(request.path)))
    session.set_library_draft(NamingLibrary())
    request = session.initialize_library()
    assert request.operation is Operation.INITIALIZE and request.expected is None
    runner.finish(StoreResult(request, Outcome.COMMITTED, loaded(request.path)))
    raises("invalid_revision", lambda: session.set_library_draft(NamingLibrary(revision=1)))
    request = session.save_library()
    assert request.candidate.revision == request.expected.revision == 0
    runner.finish(StoreResult(request, Outcome.COMMITTED, loaded(request.path, 1)))
    assert session.state.library_draft.base_token.revision == 1


def test_stale_load_path_and_foreign_resource_do_not_apply(setup, tmp_path):
    session, runner = setup
    request = session.load_library()
    session.set_binding_draft(NamingBinding(NamingMode.SHARED, str(tmp_path / "other.json"), "builtin.downloader"))
    foreign = replace(request, path=tmp_path / "foreign.json")
    assert not session.accept_result(StoreResult(foreign, Outcome.READ_ONLY, loaded(foreign.path)))
    assert session.state.pending == request
    runner.finish(StoreResult(request, Outcome.READ_ONLY, loaded(request.path)))
    assert session.state.library is None
    assert session.state.outcomes[-1].request == request
    assert session.state.pending is None


def test_load_after_new_draft_cannot_overwrite_or_rebase(setup):
    session, runner = setup
    base = seed(session, runner)
    request = session.reload(Resource.LIBRARY)
    session.set_library_draft(session.state.library_draft.library.edit_template("custom.one", template="{title}"))
    draft = session.state.library_draft
    runner.finish(StoreResult(request, Outcome.READ_ONLY, loaded(request.path, 1)))
    assert session.state.library_draft is draft
    assert draft.base_token is base.token
    assert session.state.library == base


def test_reload_observation_does_not_rebase_dirty_draft(setup):
    session, runner = setup
    base = seed(session, runner)
    draft = session.state.library_draft
    request = session.reload(Resource.LIBRARY)
    runner.finish(StoreResult(request, Outcome.READ_ONLY, loaded(request.path, 2)))
    assert session.state.library.token.revision == 2
    assert session.state.library_draft is draft and draft.base_token is base.token
    assert session.save_library().expected == base.token


@pytest.mark.parametrize("mode", [NamingMode.SHARED, NamingMode.LEGACY_LOCAL])
def test_stale_save_committed_record_preserves_old_path_draft(setup, tmp_path, mode):
    session, runner = setup
    seed(session, runner)
    draft = session.state.library_draft
    request = session.save_library()
    raises("busy", lambda: session.set_library_draft(draft.library))
    binding = NamingBinding(mode, str(tmp_path / "new.json"), "builtin.downloader") if mode is NamingMode.SHARED else NamingBinding()
    session.set_binding_draft(binding)  # Changes generation during Library write.
    committed = LoadedNamingLibrary(replace(draft.library, revision=1), LibraryToken(request.path, 1, "1" * 64))
    runner.finish(StoreResult(request, Outcome.COMMITTED, committed))
    assert session.state.library_draft is draft
    assert session.state.library is None
    assert session.state.outcomes[-1].observation is committed
    raises("draft_path_mismatch", session.save_library)


def test_duplicate_and_foreign_session_result_do_not_release_pending(setup):
    session, runner = setup
    first = session.load_library()
    result = StoreResult(first, Outcome.READ_ONLY, loaded(first.path))
    assert runner.finish(result)
    second = session.load_library()
    assert not session.accept_result(result)
    foreign = replace(second, operation_id=uuid4())
    assert not session.accept_result(StoreResult(foreign, Outcome.READ_ONLY, loaded(foreign.path)))
    assert session.state.pending is second


@pytest.mark.parametrize("method", ["load_library", "load_binding", "save_library", "save_binding", "initialize_library"])
def test_single_flight_has_no_queue(setup, method):
    session, runner = setup
    session.load_library()
    raises("busy", getattr(session, method))
    assert len(runner.calls) == 1


@pytest.mark.parametrize("code", ["stale_save", "lock_timeout", "cancelled_before_commit", "invalid_document", "permission_denied"])
def test_failure_keeps_draft_base_and_outcome(setup, code):
    session, runner = setup
    seed(session, runner)
    draft = session.state.library_draft
    request = session.save_library()
    runner.finish(failure(request, code))
    assert session.state.library_draft is draft
    assert session.state.outcomes[-1].failure.code == code
    assert session.state.pending is None
    if code == "stale_save":
        raises("reconciliation_required", session.save_library)


def test_unknown_reconcile_original_resource_no_blind_retry(setup, tmp_path):
    session, runner = setup
    seed(session, runner)
    draft = session.state.library_draft
    request = session.save_library()
    runner.finish(failure(request, "commit_outcome_unknown", Outcome.UNKNOWN))
    raises("reconciliation_required", session.save_library)
    raises("reload_required", lambda: session.acknowledge_reconciliation(request.operation_id))
    session.set_binding_draft(NamingBinding(NamingMode.SHARED, str(tmp_path / "other.json"), "builtin.downloader"))
    reconcile = session.reconcile(request.operation_id)
    assert reconcile.path == request.path and reconcile.reconciliation
    runner.finish(StoreResult(reconcile, Outcome.READ_ONLY, loaded(request.path, 1)))
    assert session.state.library is None
    assert session.state.library_draft is draft
    assert session.state.reconciliations[0].observed.token.revision == 1
    session.acknowledge_reconciliation(request.operation_id)
    assert not session.state.reconciliations
    assert session.state.library_draft.base_token.revision == 0


@pytest.mark.parametrize("resource, operation", [
    (Resource.LIBRARY, Operation.INITIALIZE),
    (Resource.LIBRARY, Operation.SAVE),
    (Resource.BINDING, Operation.SAVE),
])
def test_unknown_write_outcome_invariant(tmp_path, resource, operation):
    path = tmp_path / ("library.json" if resource is Resource.LIBRARY else "binding.json")
    candidate = NamingLibrary() if resource is Resource.LIBRARY else NamingBinding()
    expected = (None if operation is Operation.INITIALIZE else
                LibraryToken(path, 0, "0" * 64) if resource is Resource.LIBRARY else
                MissingNamingBinding(path))
    request = StoreRequest(resource, operation, path, 0, 0, candidate, expected)
    error = StoreFailure("commit_outcome_unknown", "verify", path)
    with pytest.raises(ValueError, match="Unknown commitment requires UNKNOWN outcome"):
        StoreResult(request, Outcome.NOT_COMMITTED, failure=error)
    with pytest.raises(TypeError):
        StoreResult(request, Outcome.COMMITTED, failure=error)
    result = StoreResult(request, Outcome.UNKNOWN, failure=error)
    assert result.request is request and result.failure is error
    assert result.outcome is Outcome.UNKNOWN
    # A confirmed pre-publication cancellation is still a legal failure result.
    cancelled = failure(request, "cancelled_before_commit")
    assert cancelled.outcome is Outcome.NOT_COMMITTED


def test_binding_unknown_reconciliation_preserves_newer_state(setup, tmp_path):
    session, runner = setup
    request = session.load_binding()
    missing = MissingNamingBinding(request.path)
    runner.finish(StoreResult(request, Outcome.READ_ONLY, missing))
    binding = session.state.binding_draft.binding
    session.discard_draft(Resource.BINDING)
    session.set_binding_draft(binding)
    seed(session, runner)
    request = session.save_binding()
    # Editing the other resource is legal, and makes this write completion stale.
    session.set_library_draft(session.state.library_draft.library.edit_template("custom.one", template="{title}"))
    before = session.state
    result = failure(request, "commit_outcome_unknown", Outcome.UNKNOWN)
    assert runner.finish(result)
    assert session.state.binding is before.binding
    assert session.state.binding_draft is before.binding_draft
    assert session.state.library_draft is before.library_draft
    assert session.state.library_path == before.library_path
    assert session.state.outcomes[-1] is result
    requirement = session.state.reconciliations[0]
    assert requirement.result is result
    assert requirement.result.request.resource is Resource.BINDING
    assert requirement.result.request.path == session.binding_path
    calls = len(runner.calls)
    raises("reconciliation_required", session.save_binding)
    assert len(runner.calls) == calls
    session.set_binding_draft(NamingBinding(NamingMode.SHARED, str(tmp_path / "new-library.json"), "builtin.downloader"))
    newer = session.state
    reconcile = session.reconcile(request.operation_id)
    assert reconcile.resource is Resource.BINDING
    assert reconcile.path == request.path and reconcile.reconciliation
    runner.finish(StoreResult(reconcile, Outcome.READ_ONLY, missing))
    assert session.state.binding_draft is newer.binding_draft
    assert session.state.library_path == newer.library_path
    assert session.state.reconciliations[0].observed is missing


def test_binding_observation_and_library_independent_outcomes(setup):
    session, runner = setup
    # Binding draft created before Load intentionally has no base.
    request = session.load_binding()
    missing = MissingNamingBinding(request.path)
    runner.finish(StoreResult(request, Outcome.READ_ONLY, missing))
    raises("binding_observation_required", session.save_binding)
    binding = session.state.binding_draft.binding
    session.discard_draft(Resource.BINDING)
    session.set_binding_draft(binding)
    seed(session, runner)
    request = session.save_library()
    runner.finish(StoreResult(request, Outcome.COMMITTED, loaded(request.path, 1)))
    request = session.save_binding()
    assert request.expected is missing
    raises("busy", lambda: session.set_binding_draft(NamingBinding()))
    draft = session.state.binding_draft
    runner.finish(failure(request, "stale_binding"))
    assert session.state.binding_draft is draft
    assert session.state.library.token.revision == 1
    assert [x.outcome for x in session.state.outcomes[-2:]] == [Outcome.COMMITTED, Outcome.NOT_COMMITTED]


def test_cancel_and_close_do_not_end_pending_or_erase_success(setup):
    session, runner = setup
    seed(session, runner)
    request = session.save_library()
    assert not session.request_close()
    assert runner.calls[-1][1].is_set() and session.state.cancellation_requested
    assert session.state.pending is request
    runner.finish(StoreResult(request, Outcome.COMMITTED, loaded(request.path, 1)))
    assert session.request_close() and not session.state.cancellation_requested
    assert session.state.outcomes[-1].outcome is Outcome.COMMITTED
    assert not session.cancel()


def test_close_keeps_unknown_reconciliation(setup):
    session, runner = setup
    seed(session, runner)
    request = session.save_library()
    assert not session.request_close()
    runner.finish(failure(request, "unexpected_error", Outcome.UNKNOWN))
    assert session.request_close()
    assert session.state.reconciliations[0].result.request is request


def test_rejected_submission_releases_pending_but_ambiguous_dispatch_does_not(setup):
    session, runner = setup
    def rejected(*args):
        raise SubmissionRejected("submission_failed")
    runner.submit = rejected
    session.load_library()
    assert session.state.pending is None
    assert session.state.outcomes[-1].failure.operation == "submit"
    def ambiguous(*args):
        raise RuntimeError("May already be started")
    runner.submit = ambiguous
    with pytest.raises(RuntimeError):
        session.load_library()
    assert session.state.pending and session.state.cancellation_requested
    request = session.state.pending
    assert session.accept_result(failure(request, "unexpected_error", Outcome.READ_ONLY))


def test_owner_thread_enforced(setup):
    session, runner = setup
    errors = []
    def outside():
        try:
            session.load_library()
        except NamingSessionError as error:
            errors.append(error.code)
    thread = Thread(target=outside)
    thread.start()
    thread.join(5)
    assert not thread.is_alive() and errors == ["wrong_thread"] and not runner.calls


def test_models_are_frozen_and_reject_mutable_request_payload(setup):
    session, runner = setup
    request = session.load_library()
    result = StoreResult(request, Outcome.READ_ONLY, loaded(request.path))
    for value, field in [(request, "path"), (result, "outcome"), (session.state, "library"), (result.observation.library, "templates")]:
        with pytest.raises(FrozenInstanceError):
            setattr(value, field, [])
    with pytest.raises(TypeError):
        replace(request, operation=Operation.INITIALIZE, candidate={})
    with pytest.raises(TypeError):
        StoreFailure("io_error", "load", request.path, [])
    with pytest.raises(TypeError):
        ErrorDetail("Error", "message", issues=[])
    with pytest.raises(TypeError):
        StoreResult(request, Outcome.READ_ONLY, {})
    for build in (lambda: LibraryDraft(request.path, {}, None), lambda: BindingDraft({}, None),
                  lambda: SessionState(outcomes=[]), lambda: Reconciliation({}),
                  lambda: Unavailable(request.path, {})):
        with pytest.raises(TypeError):
            build()
    with pytest.raises(ValueError):
        replace(request, timeout=float("inf"))


def test_resolution_is_explicit_candidate_not_fallback_or_activation(setup):
    session, runner = setup
    seed(session, runner)
    assert session.resolve_template() == "{artist} - {title}"
    binding = replace(session.state.binding_draft.binding, selected_template_id="custom.one")
    session.set_binding_draft(binding)
    assert session.resolve_template() == "【{artist}】 {title}"
    session.set_binding_draft(replace(binding, selected_template_id="missing.id"))
    with pytest.raises(NamingLibraryError) as caught:
        session.resolve_template()
    assert caught.value.code == "missing_template"


def test_outcome_history_is_bounded_but_unknown_requirement_survives(setup):
    session, runner = setup
    seed(session, runner)
    request = session.save_library()
    runner.finish(failure(request, "commit_outcome_unknown", Outcome.UNKNOWN))
    for _ in range(35):
        read = session.load_library()
        runner.finish(StoreResult(read, Outcome.READ_ONLY, loaded(read.path)))
    assert len(session.state.outcomes) == 32
    assert session.state.reconciliations[0].result.request.operation_id == request.operation_id


def test_binding_commit_then_library_failure_are_independent(setup):
    session, runner = setup
    request = session.load_binding()
    runner.finish(StoreResult(request, Outcome.READ_ONLY, MissingNamingBinding(request.path)))
    binding = session.state.binding_draft.binding
    session.discard_draft(Resource.BINDING)
    session.set_binding_draft(binding)
    request = session.save_binding()
    committed = LoadedNamingBinding(binding, BindingToken(request.path, "1" * 64))
    runner.finish(StoreResult(request, Outcome.COMMITTED, committed))
    seed(session, runner)
    draft = session.state.library_draft
    request = session.save_library()
    runner.finish(failure(request, "permission_denied"))
    assert session.state.binding is committed and session.state.binding_draft.base is committed
    assert session.state.library_draft is draft
    assert any(x.observation is committed for x in session.state.outcomes)


def test_new_session_cannot_accept_another_sessions_result(setup):
    session, runner = setup
    first = session.load_library()
    other = NamingSession(ManualRunner(), binding_path=session.binding_path)
    other.set_binding_draft(session.state.binding_draft.binding)
    second = other.load_library()
    assert first.operation_id != second.operation_id
    assert not other.accept_result(StoreResult(first, Outcome.READ_ONLY, loaded(first.path)))
    assert other.state.pending is second


@pytest.mark.parametrize("changes", [
    {"binding_generation": True}, {"draft_generation": -1}, {"timeout": True},
    {"operation_id": "uuid"}, {"expected": {}}, {"candidate": []},
])
def test_invalid_request_fields_rejected(setup, changes):
    session, runner = setup
    request = session.load_library()
    with pytest.raises((TypeError, ValueError)):
        replace(request, **changes)


def test_import_has_no_qt_media_or_persistence_side_effects(tmp_path):
    import os
    import subprocess
    import sys
    appdata = tmp_path / "not-created"
    result = subprocess.run([sys.executable, "-B", "-c",
        "import sys; import music_renamer_gui.naming_session; "
        "assert not any(x.startswith('PySide6') for x in sys.modules); "
        "assert 'music_renamer_gui.controller' not in sys.modules; "
        "assert 'music_renamer_gui.workers' not in sys.modules"],
        env=dict(os.environ, APPDATA=str(appdata), PYTHONDONTWRITEBYTECODE="1"),
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not appdata.exists()

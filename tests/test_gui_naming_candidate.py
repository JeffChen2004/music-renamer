"""Candidate-only Host loads: no settings, activation or media operations."""

from dataclasses import FrozenInstanceError, replace
from threading import Thread, get_ident
from uuid import uuid4

import pytest

from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition, serialize_naming_library
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
)
from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.naming_application import NamingApplicationHost
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, MissingNamingBinding, NamingBinding, NamingMode,
)
from music_renamer_gui.naming_session import (
    NamingSession, NamingSessionError, Operation, Outcome, Resource, StoreFailure, StoreResult,
    SubmissionRejected,
)
from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner
from music_renamer_gui.naming_close import commit_naming_close


@pytest.fixture(autouse=True)
def forbid_media(monkeypatch, tmp_path):
    from music_renamer_core import MutagenMetadataReader, RenameExecutor, UndoExecutor
    def forbidden(*args, **kwargs):
        raise AssertionError("Candidate tests must never read or mutate media")
    monkeypatch.setattr(MutagenMetadataReader, "read", forbidden)
    monkeypatch.setattr(RenameExecutor, "execute", forbidden)
    monkeypatch.setattr(UndoExecutor, "undo", forbidden)
    isolated_appdata = tmp_path / "unused-appdata"
    monkeypatch.setenv("APPDATA", str(isolated_appdata))
    yield
    assert not isolated_appdata.exists()


class Runner:
    def __init__(self):
        self.calls = []

    def submit(self, request, cancellation, callback):
        self.calls.append((request, cancellation, callback))

    def finish(self, observation=None, *, code=None, index=-1):
        request, _, callback = self.calls[index]
        result = StoreResult(request, Outcome.READ_ONLY, observation,
            StoreFailure(code, "load", request.path) if code else None)
        callback(result)
        return result


@pytest.fixture
def env(qapp, tmp_path):
    runner = Runner()
    controller = ApplicationController()
    current = [lambda: True]
    host = NamingApplicationHost(controller, binding_path=tmp_path / "binding.json",
        runner=runner, owner_current=lambda: current[0]())
    host.start()
    runner.finish(MissingNamingBinding(host.session.binding_path))
    yield host, controller, runner, current
    current[0] = lambda: True
    host.cancel_candidate_preview()
    if host.session.state.pending:
        runner.finish(code="cancelled_read")
    host.request_close()


def loaded(path, revision=0, digest="a"):
    library = NamingLibrary(revision=revision,
        templates=(TemplateDefinition("custom.one", "One", "{title}"),))
    return LoadedNamingLibrary(library, LibraryToken(path, revision, digest * 64))


def controller_state(controller):
    # Identity-sensitive safety fields as well as the complete current state.
    return dict(vars(controller))


@pytest.mark.parametrize("legacy", [False, True])
def test_confirmed_preview_is_readonly(env, tmp_path, legacy):
    host, controller, runner, _ = env
    if legacy:
        host.session.load_binding()
        runner.finish(LoadedNamingBinding(NamingBinding(),
            BindingToken(host.session.binding_path, "b" * 64)))
    before = controller_state(controller)
    binding = host.session.state.binding
    identity = host.request_candidate_preview(tmp_path / "library.json")
    assert host.candidate_preview.intent_id == identity
    assert not host.candidate_preview.eligible
    value = loaded(tmp_path / "library.json")
    terminal = runner.finish(value)
    preview = host.candidate_preview
    assert preview.eligible and preview.loaded is value
    assert preview.result is terminal and preview.operation_id == terminal.request.operation_id
    assert preview.templates == value.library.available_templates
    assert preview.binding is binding
    assert host.session.state.binding is binding
    assert host.session.state.binding_draft is None
    assert host.session.state.library_draft is None
    assert controller_state(controller) == before
    assert all(call[0].operation is Operation.LOAD for call in runner.calls)
    with pytest.raises(FrozenInstanceError):
        preview.eligible = False


@pytest.mark.parametrize("code", ["invalid_document", "unsupported_schema", "permission_denied", "busy"])
def test_candidate_failures_remain_distinct(env, tmp_path, code):
    host, controller, runner, _ = env
    before = controller_state(controller)
    host.request_candidate_preview(tmp_path / "library.json")
    runner.finish(code=code)
    assert host.candidate_preview.failure.code == code
    assert not host.candidate_preview.eligible
    assert controller_state(controller) == before


def test_missing_is_not_failure_or_empty_library(env, tmp_path):
    host, _, runner, _ = env
    path = tmp_path / "absent.json"
    host.request_candidate_preview(path)
    runner.finish(MissingNamingLibrary(path))
    assert host.candidate_preview.result.observation == MissingNamingLibrary(path)
    assert host.candidate_preview.loaded is None
    assert host.candidate_preview.failure is None
    assert not host.candidate_preview.eligible


def test_path_rejection_has_no_side_effect(env):
    host, controller, runner, _ = env
    before, state, count = controller_state(controller), host.session.state, len(runner.calls)
    with pytest.raises(Exception):
        host.request_candidate_preview("relative.json")
    assert host.session.state is state and len(runner.calls) == count
    assert controller_state(controller) == before


@pytest.mark.parametrize("path", [None, {}, [], 123])
def test_explicit_candidate_path_never_uses_appdata_default(env, path):
    host, _, runner, _ = env
    before = host.session.state
    with pytest.raises(TypeError, match="explicit candidate path"):
        host.request_candidate_preview(path)
    with pytest.raises(TypeError, match="explicit candidate path"):
        host.session.load_library_candidate(path)
    assert host.session.state is before and len(runner.calls) == 1


@pytest.mark.parametrize("busy", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_media_busy_rejected(env, tmp_path, busy):
    host, controller, runner, _ = env
    controller.busy_task = busy
    with pytest.raises(NamingSessionError, match="media_busy"):
        host.request_candidate_preview(tmp_path / "library.json")
    assert len(runner.calls) == 1
    controller.busy_task = BusyTask.NONE


def test_supersede_keeps_terminal_ownership_and_only_latest_candidate(env, tmp_path):
    host, controller, runner, _ = env
    before = controller_state(controller)
    a, b, c = (tmp_path / name for name in ("a.json", "b.json", "c.json"))
    first = host.request_candidate_preview(a)
    pending = host.session.state.pending
    host.request_candidate_preview(b)
    last = host.request_candidate_preview(c)
    assert first != last and host.session.state.pending is pending
    assert len(runner.calls) == 2 and runner.calls[-1][1].is_set()
    terminal = runner.finish(loaded(a))
    assert terminal in host.session.state.outcomes
    assert len(runner.calls) == 3 and runner.calls[-1][0].path == c
    assert not host.candidate_preview.eligible
    runner.finish(loaded(c))
    assert host.candidate_preview.eligible and host.candidate_preview.intent_id == last
    assert controller_state(controller) == before


@pytest.mark.parametrize("invalidate", ["revision", "generation", "binding", "cancel", "owner"])
def test_stale_completion_never_eligible(env, tmp_path, invalidate):
    host, controller, runner, current = env
    path = tmp_path / "library.json"
    host.request_candidate_preview(path)
    if invalidate == "revision":
        controller.set_template_text("working {title}")
    elif invalidate == "generation":
        controller.set_naming_readiness(NamingReadiness.BLOCKED, error="newer")
    elif invalidate == "binding":
        host.session.set_binding_draft(NamingBinding())
    elif invalidate == "cancel":
        host.cancel_candidate_preview()
    else:
        current[0] = lambda: False
    before = controller_state(controller)
    terminal = runner.finish(loaded(path))
    assert not host.candidate_preview.eligible
    assert host.session.state.pending is None
    assert host.session.state.outcomes[-1] is terminal
    assert controller_state(controller) == before


def test_repeat_and_different_token_replace_preview(env, tmp_path):
    host, _, runner, _ = env
    path = tmp_path / "library.json"
    host.request_candidate_preview(path)
    runner.finish(loaded(path))
    old = host.candidate_preview
    host.request_candidate_preview(path)
    assert not host.candidate_preview.eligible
    runner.finish(loaded(path, 1, "b"))
    assert host.candidate_preview.eligible
    assert host.candidate_preview.intent_id != old.intent_id
    assert host.candidate_preview.loaded.token != old.loaded.token


def test_foreign_duplicate_delivery_does_not_release_owner(env, tmp_path):
    host, _, runner, _ = env
    path = tmp_path / "library.json"
    host.request_candidate_preview(path)
    request = host.session.state.pending
    foreign = replace(request, operation_id=uuid4())
    assert not host.receive(StoreResult(foreign, Outcome.READ_ONLY, loaded(path)))
    assert host.session.state.pending is request
    terminal = runner.finish(loaded(path))
    assert not host.receive(terminal)
    assert host.candidate_preview.eligible


def test_close_during_admission_prevents_io(env, tmp_path):
    host, controller, runner, _ = env
    before = controller_state(controller)
    results = []
    host.changed.connect(lambda: results.append(host.request_close()))
    host.request_candidate_preview(tmp_path / "library.json")
    assert results and not results[0]
    assert len(runner.calls) == 1 and host.session.state.pending is None
    assert not host.candidate_preview.eligible
    assert controller_state(controller) == before


def test_close_pending_retains_terminal_without_successor(env, tmp_path):
    host, controller, runner, _ = env
    before = controller_state(controller)
    path = tmp_path / "library.json"
    host.request_candidate_preview(path)
    host.request_candidate_preview(tmp_path / "next.json")
    assert not host.request_close()
    assert runner.calls[-1][1].is_set()
    runner.finish(loaded(path))
    assert len(runner.calls) == 2 and not host.candidate_preview.eligible
    assert host.request_close() and controller_state(controller) == before


def test_owner_callback_close_before_admission(env, tmp_path):
    host, _, runner, current = env
    current[0] = lambda: host.request_close()
    with pytest.raises(NamingSessionError):
        host.request_candidate_preview(tmp_path / "library.json")
    assert len(runner.calls) == 1


def test_submission_rejection_does_not_block_controller(env, tmp_path):
    host, controller, runner, _ = env
    before = controller_state(controller)
    def reject(*args):
        raise SubmissionRejected("submission_failed")
    runner.submit = reject
    host.request_candidate_preview(tmp_path / "library.json")
    assert host.session.state.pending is None
    assert host.candidate_preview.failure.code == "submission_failed"
    assert host.request_close() and controller_state(controller) == before


def test_native_candidate_load_only(qtbot, tmp_path):
    path = tmp_path / "native.json"
    value = NamingLibraryStore(path).initialize(NamingLibrary())
    original = path.read_bytes()
    owner_thread = get_ident()
    threads = []
    def native_factory(candidate_path):
        threads.append(get_ident())
        assert get_ident() != owner_thread
        return NamingLibraryStore(candidate_path)
    host = NamingApplicationHost(ApplicationController(), binding_path=tmp_path / "missing-binding.json",
        runner=ThreadPoolStoreRunner(library_factory=native_factory))
    host.start()
    qtbot.waitUntil(lambda: host.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    before = controller_state(host.controller)
    host.request_candidate_preview(path)
    qtbot.waitUntil(lambda: host.session.state.pending is None)
    assert host.candidate_preview.eligible
    assert host.candidate_preview.loaded == value
    assert len(threads) == 1 and threads[0] != owner_thread
    assert path.read_bytes() == original
    assert not host.session.binding_path.exists()
    assert not host.session.binding_path.with_name("missing-binding.json.lock").exists()
    assert controller_state(host.controller) == before
    assert host.request_close()


def test_session_candidate_cursor_is_not_binding_or_selection(qapp, tmp_path):
    runner = Runner()
    session = NamingSession(runner, binding_path=tmp_path / "binding.json")
    session.load_binding()
    runner.finish(MissingNamingBinding(session.binding_path))
    before = session.state
    request = session.load_library_candidate(tmp_path / "library.json")
    assert request.resource is Resource.LIBRARY and request.operation is Operation.LOAD
    assert session.state.binding is before.binding
    assert session.state.binding_generation == before.binding_generation
    assert session.state.binding_draft is None and session.state.library_draft is None
    assert session.state.draft_generation == before.draft_generation + 1
    with pytest.raises(NamingSessionError, match="busy"):
        session.load_library_candidate(tmp_path / "other.json")
    runner.finish(loaded(request.path))
    with pytest.raises(NamingSessionError, match="shared_selection_required"):
        session.resolve_template()


def test_session_candidate_does_not_discard_existing_draft(env, tmp_path):
    host, _, _, _ = env
    host.session.set_binding_draft(NamingBinding())
    state = host.session.state
    with pytest.raises(NamingSessionError, match="draft_present"):
        host.session.load_library_candidate(tmp_path / "library.json")
    assert host.session.state is state


def test_unknown_requirement_blocks_candidate_without_acknowledgement(env, tmp_path):
    host, controller, runner, _ = env
    host.session.set_binding_draft(NamingBinding())
    request = host.session.save_binding()
    # This write is test setup through the existing Session, not the candidate API.
    terminal = StoreResult(request, Outcome.UNKNOWN,
        failure=StoreFailure("commit_outcome_unknown", "verify", request.path))
    host.receive(terminal)
    host.session.discard_draft(Resource.BINDING)
    controller.set_naming_readiness(NamingReadiness.LEGACY_READY)
    before, count = host.session.state, len(runner.calls)
    with pytest.raises(NamingSessionError, match="reconciliation_required"):
        host.request_candidate_preview(tmp_path / "library.json")
    assert host.session.state is before and len(runner.calls) == count
    assert before.reconciliations[0].result is terminal


def test_reservation_blocks_candidate_and_release_preserves_legacy(env, tmp_path):
    host, controller, runner, current = env
    check = host.close_preflight()
    codes = []
    def during_validation():
        try:
            host.request_candidate_preview(tmp_path / "library.json")
        except NamingSessionError as error:
            codes.append(error.code)
        return False  # veto; reservation must be released
    current[0] = during_validation
    assert not commit_naming_close(check)
    assert codes == ["busy"] and len(runner.calls) == 1
    current[0] = lambda: True
    host.request_candidate_preview(tmp_path / "library.json")
    runner.finish(loaded(tmp_path / "library.json"))
    assert host.candidate_preview.eligible
    assert controller.naming_readiness is NamingReadiness.LEGACY_READY


def test_wrong_thread_and_shared_selector_still_rejected(env, tmp_path):
    host, _, runner, _ = env
    errors = []
    def foreign():
        try:
            host.request_candidate_preview(tmp_path / "library.json")
        except NamingSessionError as error:
            errors.append(error.code)
    thread = Thread(target=foreign)
    thread.start()
    thread.join(timeout=2)
    assert not thread.is_alive() and errors == ["wrong_thread"]
    with pytest.raises(NamingSessionError, match="shared_configuration_required"):
        host.request_template_selection("custom.one")
    assert len(runner.calls) == 1


def test_startup_pending_and_failed_not_legacy_candidates(qapp, tmp_path):
    runner = Runner()
    host = NamingApplicationHost(ApplicationController(), runner=runner,
        binding_path=tmp_path / "binding.json")
    with pytest.raises(NamingSessionError, match="legacy_observation_required"):
        host.request_candidate_preview(tmp_path / "library.json")
    host.start()
    with pytest.raises(NamingSessionError, match="busy"):
        host.request_candidate_preview(tmp_path / "library.json")
    runner.finish(code="invalid_document")
    with pytest.raises(NamingSessionError, match="legacy_observation_required"):
        host.request_candidate_preview(tmp_path / "library.json")
    assert len(runner.calls) == 1 and host.request_close()


def test_owner_callback_input_change_rejects_admission(env, tmp_path):
    host, controller, runner, current = env
    def changed():
        controller.set_template_text("newer {title}")
        return True
    current[0] = changed
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        host.request_candidate_preview(tmp_path / "library.json")
    assert len(runner.calls) == 1 and controller.template_text == "newer {title}"


def test_changed_signal_invalidates_before_dispatch(env, tmp_path):
    host, controller, runner, _ = env
    host.changed.connect(lambda: controller.set_template_text("newer {title}"))
    host.request_candidate_preview(tmp_path / "library.json")
    assert len(runner.calls) == 1 and not host.candidate_preview.eligible
    assert controller.template_text == "newer {title}"


def test_completion_callback_close_records_terminal_without_preview(env, tmp_path):
    host, controller, runner, current = env
    path = tmp_path / "library.json"
    host.request_candidate_preview(path)
    before = controller_state(controller)
    current[0] = lambda: host.request_close()
    terminal = runner.finish(loaded(path))
    assert host.session.state.outcomes[-1] is terminal
    assert host.candidate_preview.result is terminal and not host.candidate_preview.eligible
    assert controller_state(controller) == before


def test_completion_callback_new_intent_cannot_be_overwritten(env, tmp_path):
    host, _, runner, current = env
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    host.request_candidate_preview(a)
    replacements = []
    def replace_once():
        current[0] = lambda: True
        replacements.append(host.request_candidate_preview(b))
        return True
    current[0] = replace_once
    terminal = runner.finish(loaded(a))
    assert terminal in host.session.state.outcomes
    assert host.session.state.pending.path == b
    assert host.candidate_preview.intent_id == replacements[0]
    assert not host.candidate_preview.eligible
    runner.finish(loaded(b))
    assert host.candidate_preview.eligible and host.candidate_preview.path == b


def test_callback_exception_retains_outcome_and_never_grants_preview(env, tmp_path):
    host, _, runner, current = env
    path = tmp_path / "library.json"
    host.request_candidate_preview(path)
    def fail():
        raise RuntimeError("ownership callback")
    current[0] = fail
    with pytest.raises(RuntimeError, match="ownership callback"):
        runner.finish(loaded(path))
    current[0] = lambda: True
    assert host.session.state.pending is None
    assert host.candidate_preview.result is host.session.state.outcomes[-1]
    assert not host.candidate_preview.eligible


def test_binding_reload_invalidates_old_preview(env, tmp_path):
    host, _, runner, _ = env
    path = tmp_path / "library.json"
    host.request_candidate_preview(path)
    runner.finish(loaded(path))
    assert host.candidate_preview.eligible
    host.session.load_binding()
    runner.finish(MissingNamingBinding(host.session.binding_path))
    assert not host.candidate_preview.eligible


def test_pending_cancel_then_new_intent_requires_new_completion(env, tmp_path):
    host, _, runner, _ = env
    path = tmp_path / "library.json"
    host.request_candidate_preview(path)
    host.cancel_candidate_preview()
    terminal = runner.finish(loaded(path))
    assert not host.candidate_preview.eligible
    identity = host.request_candidate_preview(path)
    assert not host.receive(terminal)
    assert host.session.state.pending is runner.calls[-1][0]
    runner.finish(loaded(path))
    assert host.candidate_preview.eligible and host.candidate_preview.intent_id == identity


def test_plan_preflight_and_undo_are_preserved(env, tmp_path):
    from datetime import datetime, timezone
    from music_renamer_core import ExecutionResult, PreflightResult, RenamePlan, TransactionOutcome
    host, controller, runner, _ = env
    controller.select_folder(tmp_path)
    plan = RenamePlan(())
    assert controller.accept_plan(plan, revision=controller.input_revision,
        naming_generation=controller.naming_generation)
    now = datetime.now(timezone.utc)
    controller.record_execution_result(ExecutionResult(uuid4(), plan.plan_id, now, now,
        TransactionOutcome.SUCCEEDED, ()))
    controller.latest_preflight = PreflightResult(plan.plan_id, now, ())
    before = controller_state(controller)
    host.request_candidate_preview(tmp_path / "library.json")
    runner.finish(loaded(tmp_path / "library.json"))
    assert controller_state(controller) == before
    assert controller.active_plan is plan and controller.undoable_execution is before["undoable_execution"]


@pytest.mark.parametrize("content,code", [(None, None), (b"{", "invalid_document"),
    ("future", "unsupported_schema")])
def test_native_read_failures_do_not_write_or_fallback(qtbot, tmp_path, content, code):
    path = tmp_path / "candidate.json"
    if content == "future":
        content = serialize_naming_library(NamingLibrary()).replace(
            '"schema_version": 1', '"schema_version": 999').encode("utf-8")
    if content is not None:
        path.write_bytes(content)  # deliberately invalid isolated fixture only
    original_entries = set(tmp_path.iterdir())
    host = NamingApplicationHost(ApplicationController(), binding_path=tmp_path / "binding.json")
    host.start()
    qtbot.waitUntil(lambda: host.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    before = controller_state(host.controller)
    host.request_candidate_preview(path)
    qtbot.waitUntil(lambda: host.session.state.pending is None)
    preview = host.candidate_preview
    assert not preview.eligible
    if code:
        assert preview.failure.code == code
        assert path.read_bytes() == content
    else:
        assert preview.result.observation == MissingNamingLibrary(path)
    assert set(tmp_path.iterdir()) == original_entries
    assert controller_state(host.controller) == before and host.request_close()


@pytest.mark.parametrize("hosted", [False, True], ids=["session", "host"])
@pytest.mark.parametrize("same_path", [True, False], ids=["same-path", "different-path"])
def test_shared_candidate_rejected_without_mutation(qapp, tmp_path, hosted, same_path):
    runner = Runner()
    path = tmp_path / "library.json"
    binding_path = tmp_path / "binding.json"
    binding = LoadedNamingBinding(NamingBinding(NamingMode.SHARED, str(path), "custom.one"),
        BindingToken(binding_path, "b" * 64))
    host = (NamingApplicationHost(ApplicationController(), binding_path=binding_path, runner=runner)
            if hosted else None)
    session = host.session if host else NamingSession(runner, binding_path=binding_path)
    if host:
        host.start()
    else:
        session.load_binding()
    runner.finish(binding)
    if not host:
        session.set_binding_draft(binding.binding)
        session.load_library()
    runner.finish(loaded(path))
    session.discard_draft(Resource.BINDING)
    before = session.state
    calls = len(runner.calls)
    controller_before = controller_state(host.controller) if host else None
    last_result = host.last_result if host else None
    resolved = session.resolve_template()
    assert before.binding_draft is None and before.library_draft is None
    try:
        with pytest.raises(NamingSessionError, match="legacy_observation_required"):
            session.load_library_candidate(path if same_path else tmp_path / "other.json")
        # Identical immutable state proves cursor, observations, drafts/base,
        # generations, pending, bounded history and reconciliations all survive.
        assert session.state is before
        assert session.resolve_template() == resolved
        assert len(runner.calls) == calls
        if host:
            assert host.last_result is last_result
            assert controller_state(host.controller) == controller_before
    finally:
        if session.state.pending is not None:
            session.cancel()
            runner.finish(code="cancelled_read")
        if host:
            assert host.request_close()


def test_shared_candidate_cannot_route_to_startup_activation(qapp, tmp_path):
    runner = Runner()
    host = NamingApplicationHost(ApplicationController(), binding_path=tmp_path / "binding.json",
        runner=runner)
    path = tmp_path / "library.json"
    host.start()
    runner.finish(LoadedNamingBinding(NamingBinding(NamingMode.SHARED, str(path), "custom.one"),
        BindingToken(host.session.binding_path, "b" * 64)))
    runner.finish(loaded(path))
    host.session.discard_draft(Resource.BINDING)
    before, calls = controller_state(host.controller), len(runner.calls)
    state, terminal = host.session.state, host.last_result
    try:
        try:
            host.session.load_library_candidate(path)
        except NamingSessionError as error:
            assert error.code == "legacy_observation_required"
        else:
            # On the unfixed implementation this completion actually activates
            # the new template through startup routing, not just a fake return.
            changed = NamingLibrary(revision=1, templates=(
                TemplateDefinition("custom.one", "One", "{artist} - {title}"),))
            runner.finish(LoadedNamingLibrary(changed, LibraryToken(path, 1, "c" * 64)))
        assert controller_state(host.controller) == before
        assert host.session.state is state
        assert host.last_result is terminal
        assert len(runner.calls) == calls
    finally:
        assert host.request_close()


@pytest.mark.parametrize("failed_load", [False, True], ids=["not-loaded", "unavailable"])
def test_session_candidate_requires_confirmed_binding(qapp, tmp_path, failed_load):
    runner = Runner()
    session = NamingSession(runner, binding_path=tmp_path / "binding.json")
    if failed_load:
        session.load_binding()
        runner.finish(code="permission_denied")
    before, calls = session.state, len(runner.calls)
    try:
        with pytest.raises(NamingSessionError, match="legacy_observation_required"):
            session.load_library_candidate(tmp_path / "library.json")
        assert session.state is before and len(runner.calls) == calls
    finally:
        if session.state.pending is not None:
            session.cancel()
            runner.finish(code="cancelled_read")

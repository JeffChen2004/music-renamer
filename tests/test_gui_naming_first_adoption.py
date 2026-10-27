"""First Shared Adoption: configuration-only, isolated, no media operations."""

from dataclasses import replace
from threading import Thread
from uuid import uuid4

import pytest
from shiboken6 import delete

from music_renamer_core import ArtistAliasRule, TitleCleanupRule, TitleCleanupRuleKind
from music_renamer_core.naming_library import TemplateDefinition
from music_renamer_core.naming_library_store import NamingLibraryStore
from music_renamer_gui.controller import (
    ApplicationController, BusyTask, NamingActivationError, NamingReadiness,
)
from music_renamer_gui.naming_application import NamingApplicationHost, SelectionPhase
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, NamingBinding, NamingBindingStore, NamingMode,
)
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_session import (
    NamingSession, NamingSessionError, Operation, Outcome,
)
from test_gui_naming_connection import Runner, isolation, library, ready, values


def adopt(host, review_id, confirm=True):
    return host.adopt_library_connection(
        review_id, confirm_replace_working_configuration=confirm)


@pytest.fixture
def reviewed(ready):
    host, runner, original, current = ready
    host.request_library_connection(host.candidate_preview.intent_id, "custom.one")
    committed = runner.finish()
    shared = replace(original, library=replace(original.library,
        templates=(TemplateDefinition("custom.one", "Shared", "{artist} - {title}"),),
        artist_aliases=(ArtistAliasRule("Source", "Shared Artist"),),
        title_cleanup_rules=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, " Intro "),)),
        token=replace(original.token, sha256="d" * 64))
    terminal = runner.finish(shared)
    yield host, runner, shared, current, committed, terminal


def test_first_adoption_atomically_activates_reviewed_configuration(reviewed, monkeypatch):
    h, r, shared, _, committed, terminal = reviewed
    view = h.connection_observation
    assert view.token_changed
    c, state, calls = h.controller, h.session.state, len(r.calls)
    revision, generation, extraction = c.input_revision, c.naming_generation, c.extraction_rules
    apply = c.apply_naming_configuration
    applied, notifications = [], []

    def observe_apply(snapshot):
        applied.append(snapshot)
        return apply(snapshot)

    monkeypatch.setattr(c, "apply_naming_configuration", observe_apply)
    h.changed.connect(lambda: notifications.append((h.selection_observation.phase, h.selection_owner_available)))
    adopt(h, view.review_id)
    assert len(applied) == 1 and applied[0] is c.naming_configuration
    assert c.naming_configuration.binding is committed.observation
    assert c.naming_configuration.library is shared is terminal.observation
    assert c.template_text == "{artist} - {title}"
    assert c.artist_alias_rules == shared.library.artist_aliases
    assert c.title_cleanup_rules == shared.library.title_cleanup_rules
    assert c.extraction_rules is extraction
    assert c.input_revision == revision + 1 and c.naming_generation == generation + 1
    assert c.naming_readiness is NamingReadiness.SHARED_READY
    assert h.session.state is state and len(r.calls) == calls
    assert h.connection_observation.phase is SelectionPhase.ACTIVATED
    assert not h.connection_observation.requires_confirmation
    assert notifications == [(SelectionPhase.ACTIVATED, True)]
    before = dict(vars(c))
    with pytest.raises(NamingSessionError):
        adopt(h, view.review_id)
    assert vars(c) == before and len(applied) == 1


def test_later_retains_review_and_working_configuration(reviewed):
    h, r, _, _, _, _ = reviewed
    review = h.connection_observation
    state, before, calls = h.session.state, dict(vars(h.controller)), len(r.calls)
    assert adopt(h, review.review_id, False) is None
    assert h.session.state is state and vars(h.controller) == before and len(r.calls) == calls
    assert h.connection_observation.review_id == review.review_id
    assert h.connection_observation.review_library is review.review_library
    adopt(h, review.review_id)
    assert h.controller.naming_readiness is NamingReadiness.SHARED_READY


@pytest.mark.parametrize("confirm", [None, 0, 1, "yes", [], {}])
def test_confirmation_is_strict_bool(reviewed, confirm):
    h, r, _, current, _, _ = reviewed
    review_id = h.connection_observation.review_id
    state, before, calls = h.session.state, dict(vars(h.controller)), len(r.calls)
    current[0] = lambda: pytest.fail("Invalid consent must not invoke ownership callbacks")
    try:
        with pytest.raises(TypeError):
            adopt(h, review_id, confirm)
    finally:
        current[0] = lambda: True
    assert h.session.state is state and vars(h.controller) == before and len(r.calls) == calls


@pytest.mark.parametrize("review_id", [None, "", "custom.one", uuid4()])
def test_wrong_review_id_zero_mutation(reviewed, review_id):
    h, r, _, _, _, _ = reviewed
    before, state, calls = dict(vars(h.controller)), h.session.state, len(r.calls)
    with pytest.raises(NamingSessionError):
        adopt(h, review_id)
    assert vars(h.controller) == before and h.session.state is state and len(r.calls) == calls


@pytest.mark.parametrize("change", ["same", "different_hash", "aba"])
def test_reload_requires_fresh_review_uuid(reviewed, change):
    h, r, original, _, _, _ = reviewed
    first = h.connection_observation
    versions = [original] if change == "same" else [replace(original,
        token=replace(original.token, sha256="e" * 64))]
    if change == "aba":
        versions.append(original)
    for loaded in versions:
        h.reload_connection_sources(first.connection_id)
        r.finish(h.session.state.binding)
        r.finish(loaded)
    latest = h.connection_observation
    assert latest.review_id != first.review_id
    assert latest.review_library is versions[-1]
    before = dict(vars(h.controller))
    with pytest.raises(NamingSessionError):
        adopt(h, first.review_id)
    assert vars(h.controller) == before
    adopt(h, latest.review_id)
    assert h.controller.naming_configuration.library is versions[-1]


def test_binding_new_hash_same_path_and_id_is_not_adoptable(reviewed):
    h, r, shared, _, committed, _ = reviewed
    view = h.connection_observation
    h.reload_connection_sources(view.connection_id)
    changed = replace(committed.observation,
        token=replace(committed.observation.token, sha256="e" * 64))
    r.finish(changed)
    r.finish(shared)
    assert h.connection_observation.phase is SelectionPhase.REVIEW_READY
    before, state, calls = dict(vars(h.controller)), h.session.state, len(r.calls)
    with pytest.raises(NamingSessionError):
        adopt(h, h.connection_observation.review_id)
    assert vars(h.controller) == before and h.session.state is state and len(r.calls) == calls


@pytest.mark.parametrize("code,outcome", [
    ("commit_outcome_unknown", Outcome.UNKNOWN), ("stale_binding", Outcome.NOT_COMMITTED),
    ("permission_denied", Outcome.NOT_COMMITTED),
])
def test_readback_cannot_invent_own_committed_save(ready, code, outcome):
    h, r, shared, _ = ready
    identity = h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    saved = r.finish(code=code, outcome=outcome)
    h.reload_connection_sources(identity)
    observed = LoadedNamingBinding(NamingBinding(NamingMode.SHARED, str(shared.token.path), "custom.one"),
                                  BindingToken(h.session.binding_path, "c" * 64))
    r.finish(observed)
    r.finish(shared)
    view = h.connection_observation
    assert view.phase is SelectionPhase.REVIEW_READY and view.committed_save is None
    before, state, calls = dict(vars(h.controller)), h.session.state, len(r.calls)
    with pytest.raises(NamingSessionError):
        adopt(h, view.review_id)
    assert saved.outcome is outcome and saved in h.session.state.outcomes
    assert vars(h.controller) == before and h.session.state is state and len(r.calls) == calls


@pytest.mark.parametrize("stage", ["candidate", "save_pending", "load_pending", "missing_id"])
def test_only_confirmed_current_review_is_adoptable(ready, stage):
    h, r, original, _ = ready
    review_id = h.candidate_preview.intent_id
    if stage != "candidate":
        h.request_library_connection(review_id, "custom.one")
        if stage != "save_pending":
            r.finish()
        if stage == "missing_id":
            r.finish(replace(original, library=replace(original.library, templates=())))
    before, state, calls = dict(vars(h.controller)), h.session.state, len(r.calls)
    with pytest.raises(NamingSessionError):
        adopt(h, review_id)
    assert vars(h.controller) == before and h.session.state is state and len(r.calls) == calls


@pytest.mark.parametrize("busy", list(BusyTask)[1:])
def test_media_busy_rejects_without_invalidating_review(reviewed, busy):
    h, r, _, _, _, _ = reviewed
    review_id = h.connection_observation.review_id
    h.controller.set_busy_task(busy)
    before, calls = dict(vars(h.controller)), len(r.calls)
    with pytest.raises(NamingSessionError):
        adopt(h, review_id)
    assert vars(h.controller) == before and len(r.calls) == calls
    h.controller.set_busy_task(BusyTask.NONE)
    adopt(h, review_id)
    assert h.controller.naming_readiness is NamingReadiness.SHARED_READY


@pytest.mark.parametrize("change", [
    "close", "coordinated_close", "cancel", "generation", "revision", "extraction",
    "session", "controller", "review", "pending", "owner_lost", "exception",
])
def test_callback_invalidation_cannot_activate_or_overwrite_new_state(reviewed, change):
    h, r, shared, current, committed, _ = reviewed
    view = h.connection_observation
    c, original_session = h.controller, h.session
    checkpoint, closes = [], []

    def invalidate():
        current[0] = lambda: True
        if change == "close":
            closes.append(h.request_close())
        elif change == "coordinated_close":
            closes.append(commit_naming_close(h.close_preflight()))
        elif change == "cancel":
            h.cancel_library_connection(view.connection_id)
        elif change == "generation":
            c.set_naming_readiness(NamingReadiness.BLOCKED, error="newer owner")
        elif change == "revision":
            c.set_template_text("newer {title}")
        elif change == "extraction":
            c.set_extraction_rules(replace(c.extraction_rules, artist_quoted_title=False))
        elif change == "session":
            h.session = NamingSession(Runner(), binding_path=original_session.binding_path)
        elif change == "controller":
            h.controller = ApplicationController()
        elif change == "review":
            h.session.load_library()
            r.finish(shared)
        elif change == "pending":
            h.session.load_library()
        checkpoint.append((dict(vars(c)), dict(vars(h.controller)), h.session.state, len(r.calls)))
        if change == "exception":
            raise RuntimeError("ownership callback failed")
        return change != "owner_lost"

    current[0] = invalidate
    with pytest.raises(RuntimeError):
        adopt(h, view.review_id)
    current[0] = lambda: True
    assert vars(c) == checkpoint[0][0] and vars(h.controller) == checkpoint[0][1]
    assert h.session.state is checkpoint[0][2] and len(r.calls) == checkpoint[0][3]
    assert c.naming_configuration is None and h.controller.naming_configuration is None
    assert committed in original_session.state.outcomes
    if closes:
        assert closes == [False]  # Guard stops Close while Adoption is admitted.
    if change in ("coordinated_close", "owner_lost", "exception"):
        # Temporary veto/failure is not a permanent admission lock.
        adopt(h, view.review_id)
        assert c.naming_readiness is NamingReadiness.SHARED_READY


@pytest.mark.parametrize("catch_nested", [False, True])
def test_nested_adoption_is_busy_and_never_double_activates(reviewed, catch_nested):
    h, r, _, current, _, _ = reviewed
    review_id, calls = h.connection_observation.review_id, len(r.calls)
    before = dict(vars(h.controller))
    nested = []

    def owner():
        current[0] = lambda: True
        if catch_nested:
            with pytest.raises(NamingSessionError, match="busy"):
                adopt(h, review_id)
            nested.append(True)
        else:
            adopt(h, review_id)
        return True

    current[0] = owner
    if catch_nested:
        adopt(h, review_id)
        assert nested == [True] and h.controller.naming_readiness is NamingReadiness.SHARED_READY
        assert h.controller.input_revision == before["input_revision"] + 1
    else:
        with pytest.raises(NamingSessionError, match="busy"):
            adopt(h, review_id)
        assert vars(h.controller) == before
        adopt(h, review_id)
    assert len(r.calls) == calls


def test_close_accepted_before_adoption_is_terminal(reviewed):
    h, r, _, _, _, _ = reviewed
    review_id = h.connection_observation.review_id
    before, calls = dict(vars(h.controller)), len(r.calls)
    assert h.request_close()
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        adopt(h, review_id)
    assert vars(h.controller) == before and len(r.calls) == calls


def test_reservation_and_wrong_thread_reject_without_callbacks(reviewed):
    h, r, _, current, _, _ = reviewed
    review_id, check = h.connection_observation.review_id, h.close_preflight()
    errors, calls = [], len(r.calls)

    def reserved():
        with pytest.raises(NamingSessionError, match="busy"):
            adopt(h, review_id)
        errors.append("reserved")
        return False

    current[0] = reserved
    assert not commit_naming_close(check)
    current[0] = lambda: pytest.fail("Foreign thread must not call owner")

    def foreign():
        try:
            adopt(h, review_id)
        except NamingSessionError as error:
            errors.append(error.code)

    worker = Thread(target=foreign)
    worker.start()
    worker.join(timeout=2)
    current[0] = lambda: True
    assert not worker.is_alive() and errors == ["reserved", "wrong_thread"] and len(r.calls) == calls
    adopt(h, review_id)


@pytest.mark.parametrize("failure", ["template", "alias"])
def test_official_snapshot_validation_rejects_zero_partial_activation(reviewed, failure):
    h, r, shared, _, _, _ = reviewed
    review_id = h.connection_observation.review_id
    target, field, value = ((shared.library.templates[0], "template", "{invalid}") if failure == "template"
                            else (shared.library, "artist_aliases", (ArtistAliasRule("Source", " "),)))
    original = getattr(target, field)
    before, state, calls = dict(vars(h.controller)), h.session.state, len(r.calls)
    # Defensive validation of malformed frozen inputs, as in Controller tests.
    object.__setattr__(target, field, value)
    try:
        with pytest.raises(ValueError):
            adopt(h, review_id)
    finally:
        object.__setattr__(target, field, original)
    assert vars(h.controller) == before and h.session.state is state and len(r.calls) == calls
    adopt(h, review_id)


def test_destroyed_host_during_callback_never_calls_activation(qapp, tmp_path):
    r, current = Runner(), [lambda: True]
    c = ApplicationController()
    h = NamingApplicationHost(c, binding_path=tmp_path / "binding.json", runner=r,
                              owner_current=lambda: current[0]())
    from music_renamer_gui.naming_binding import MissingNamingBinding
    h.start()
    r.finish(MissingNamingBinding(h.session.binding_path))
    h.request_candidate_preview(tmp_path / "library.json")
    shared = library(tmp_path / "library.json")
    r.finish(shared)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    committed = r.finish()
    r.finish(shared)
    review_id, state, before, calls = h.connection_observation.review_id, h.session.state, dict(vars(c)), len(r.calls)

    def destroy():
        current[0] = lambda: True
        delete(h)
        return True

    current[0] = destroy
    with pytest.raises(NamingSessionError):
        adopt(h, review_id)
    assert vars(c) == before and h.session.state is state and len(r.calls) == calls
    assert committed in state.outcomes


def test_first_adoption_preserves_undo_and_invalidates_old_plan(ready, tmp_path):
    from datetime import datetime, timezone
    from music_renamer_core import ExecutionResult, PreflightResult, RenamePlan, TransactionOutcome
    h, r, shared, _ = ready
    c = h.controller
    c.select_folder(tmp_path)
    h.request_candidate_preview(shared.token.path)
    r.finish(shared)
    plan = RenamePlan(())
    generation = c.naming_generation
    assert c.accept_plan(plan, revision=c.input_revision, naming_generation=generation)
    now = datetime.now(timezone.utc)
    executed = ExecutionResult(uuid4(), plan.plan_id, now, now, TransactionOutcome.SUCCEEDED, ())
    c.record_execution_result(executed)
    c.latest_preflight = PreflightResult(plan.plan_id, now, ())
    undo = c.undo_executor
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    r.finish()
    r.finish(shared)
    revision = c.input_revision
    adopt(h, h.connection_observation.review_id)
    assert c.active_plan is None and c.latest_preflight is None
    assert c.undoable_execution is executed and c.undo_executor is undo
    assert c.input_revision == revision + 1
    assert not c.accept_plan(plan, revision=revision, naming_generation=generation)


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("action", ["adopt", "later", "cancel"])
def test_native_adoption_or_decline_restart_preserves_store_bytes(qtbot, tmp_path, legacy, action):
    lp, bp = tmp_path / "library.json", tmp_path / "binding.json"
    loaded = NamingLibraryStore(lp).initialize(library(lp).library)
    store = NamingBindingStore(bp)
    if legacy:
        store.save(NamingBinding(), store.load())
    local = tmp_path / "legacy-settings.json"
    local.write_bytes(b"legacy settings unchanged")
    h = NamingApplicationHost(ApplicationController(), binding_path=bp)
    h.controller.set_template_text("working {title}")
    h.start()
    qtbot.waitUntil(lambda: h.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    h.request_candidate_preview(lp)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    review = h.connection_observation
    assert review.phase is SelectionPhase.REVIEW_READY
    raw = {p: p.read_bytes() for p in (lp, bp, local)}
    if action == "adopt":
        adopt(h, review.review_id)
        assert h.controller.naming_configuration.library.token == loaded.token
    elif action == "later":
        adopt(h, review.review_id, False)
        assert h.controller.template_text == "working {title}" and not h.controller.naming_ready
    else:
        h.cancel_library_connection(review.connection_id)
        assert h.controller.template_text == "working {title}" and not h.controller.naming_ready
    assert {p: p.read_bytes() for p in raw} == raw
    assert h.request_close()
    restarted = NamingApplicationHost(ApplicationController(), binding_path=bp)
    restarted.start()
    qtbot.waitUntil(lambda: restarted.controller.naming_readiness is not NamingReadiness.PENDING)
    assert restarted.controller.naming_readiness is NamingReadiness.SHARED_READY
    assert restarted.controller.template_text == "{title}"
    assert restarted.connection_observation is None
    assert {p: p.read_bytes() for p in raw} == raw
    assert restarted.request_close()


@pytest.mark.parametrize("failure", ["missing", "corrupt", "missing_id"])
def test_native_committed_before_adoption_restart_source_failure_is_blocked(qtbot, tmp_path, failure):
    lp, bp = tmp_path / "library.json", tmp_path / "binding.json"
    lib = NamingLibraryStore(lp)
    initial = lib.initialize(library(lp).library)
    h = NamingApplicationHost(ApplicationController(), binding_path=bp)
    h.start()
    qtbot.waitUntil(lambda: h.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    h.request_candidate_preview(lp)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    assert h.connection_observation.committed_save is not None
    raw_binding = bp.read_bytes()
    assert h.request_close()
    if failure == "missing":
        lp.unlink()  # Only this test's external isolated fixture.
    elif failure == "corrupt":
        lp.write_bytes(b"{invalid")
    else:
        lib.save(initial.library.delete_template("custom.one"), initial.token)
    raw_library = lp.read_bytes() if lp.exists() else None
    restarted = NamingApplicationHost(ApplicationController(), binding_path=bp)
    restarted.start()
    qtbot.waitUntil(lambda: restarted.controller.naming_readiness is not NamingReadiness.PENDING)
    assert restarted.controller.naming_readiness is NamingReadiness.BLOCKED
    assert restarted.controller.naming_configuration is None and restarted.connection_observation is None
    assert bp.read_bytes() == raw_binding
    assert (lp.read_bytes() if lp.exists() else None) == raw_library
    assert restarted.request_close()


def test_identical_naming_values_do_not_increment_input_revision(ready):
    h, r, shared, _ = ready
    h.controller.set_template_text("{title}")
    h.request_candidate_preview(shared.token.path)
    r.finish(shared)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    r.finish()
    r.finish(shared)
    revision, generation = h.controller.input_revision, h.controller.naming_generation
    adopt(h, h.connection_observation.review_id)
    assert h.controller.input_revision == revision
    assert h.controller.naming_generation == generation + 1
    assert h.controller.naming_readiness is NamingReadiness.SHARED_READY


def test_first_adoption_keeps_existing_shared_selector_contract(reviewed):
    h, r, shared, _, _, _ = reviewed
    view = h.connection_observation
    for action in (lambda: h.request_template_selection("custom.one"),
                   h.reload_selection_sources,
                   lambda: h.adopt_selection_sources(view.review_id)):
        with pytest.raises(NamingSessionError):
            action()
    adopt(h, view.review_id)
    identity = h.request_template_selection("custom.one")
    assert h.session.state.pending.operation is Operation.SAVE
    assert h.session.state.pending.expected == h.controller.naming_configuration.binding.token
    r.finish()
    r.finish(shared)
    assert h.selection_observation.intent_id == identity
    assert h.selection_observation.phase is SelectionPhase.ACTIVATED
    assert h.connection_observation is None


@pytest.mark.parametrize("kind", ["foreign", "duplicate"])
def test_unowned_load_does_not_replace_confirmed_review(reviewed, kind):
    h, _, _, _, _, terminal = reviewed
    view, state = h.connection_observation, h.session.state
    result = terminal if kind == "duplicate" else replace(terminal,
        request=replace(terminal.request, operation_id=uuid4()))
    assert h.receive(result) is False
    assert h.session.state is state and h.connection_observation.review_id == view.review_id
    adopt(h, view.review_id)
    assert h.controller.naming_configuration.library is terminal.observation


def test_obsolete_load_never_becomes_first_adoption_grant(ready):
    h, r, shared, _ = ready
    old_id = h.candidate_preview.intent_id
    h.request_library_connection(old_id, "custom.one")
    r.finish()
    h.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="newer state")
    before = dict(vars(h.controller))
    terminal = r.finish(shared)
    with pytest.raises(NamingSessionError):
        adopt(h, old_id)
    assert vars(h.controller) == before and h.session.state.outcomes[-1] is terminal
    assert h.connection_observation.review_id is None


def test_native_unknown_matching_readback_is_not_commit_proof_but_restart_is_independent(qtbot, tmp_path):
    from music_renamer_gui.naming_binding import NamingBindingError
    from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner

    lp, bp = tmp_path / "library.json", tmp_path / "binding.json"
    NamingLibraryStore(lp).initialize(library(lp).library)

    class UnknownAfterSave(NamingBindingStore):
        def save(self, *args, **kwargs):
            super().save(*args, **kwargs)
            raise NamingBindingError("commit_outcome_unknown", "verify", self.path)

    h = NamingApplicationHost(ApplicationController(), binding_path=bp,
        runner=ThreadPoolStoreRunner(binding_factory=UnknownAfterSave))
    h.start()
    qtbot.waitUntil(lambda: h.controller.naming_readiness is NamingReadiness.LEGACY_READY)
    h.request_candidate_preview(lp)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    identity = h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    uncertain = h.session.state.outcomes[-1]
    assert uncertain.outcome is Outcome.UNKNOWN
    raw_binding, raw_library = bp.read_bytes(), lp.read_bytes()
    h.reload_connection_sources(identity)
    qtbot.waitUntil(lambda: h.session.state.pending is None)
    view, before = h.connection_observation, dict(vars(h.controller))
    assert view.phase is SelectionPhase.REVIEW_READY and view.committed_save is None
    with pytest.raises(NamingSessionError):
        adopt(h, view.review_id)
    assert vars(h.controller) == before and h.session.state.reconciliations[0].result is uncertain
    assert commit_naming_close(h.close_preflight(), allow_unresolved=True)
    restarted = NamingApplicationHost(ApplicationController(), binding_path=bp)
    restarted.start()
    qtbot.waitUntil(lambda: restarted.controller.naming_readiness is not NamingReadiness.PENDING)
    assert restarted.controller.naming_readiness is NamingReadiness.SHARED_READY
    assert restarted.connection_observation is None and not restarted.session.state.reconciliations
    assert uncertain.outcome is Outcome.UNKNOWN
    assert bp.read_bytes() == raw_binding and lp.read_bytes() == raw_library
    assert restarted.request_close()


def test_activation_rejection_keeps_review_and_releases_admission(reviewed, monkeypatch):
    h, r, _, _, _, _ = reviewed
    review_id, state = h.connection_observation.review_id, h.session.state
    before, calls = dict(vars(h.controller)), len(r.calls)
    apply = h.controller.apply_naming_configuration

    def reject(controller, snapshot):
        raise NamingActivationError("invalid_configuration")

    with monkeypatch.context() as patch:
        patch.setattr(ApplicationController, "apply_naming_configuration", reject)
        with pytest.raises(NamingActivationError, match="invalid_configuration"):
            adopt(h, review_id)
        assert vars(h.controller) == before and h.session.state is state and len(r.calls) == calls
    assert vars(h.controller) == before
    assert h.controller.apply_naming_configuration == apply
    assert h.connection_observation.review_id == review_id
    adopt(h, review_id)


def test_first_adoption_explicitly_replaces_nonempty_local_alias_and_cleanup(ready):
    h, r, shared, _ = ready
    c = h.controller
    c.set_artist_alias_rules((ArtistAliasRule("Local Source", "Local Artist"),))
    c.set_title_cleanup_rules((TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, " Local "),))
    extraction = c.extraction_rules
    h.request_candidate_preview(shared.token.path)
    r.finish(shared)
    h.request_library_connection(h.candidate_preview.intent_id, "custom.one")
    r.finish()
    r.finish(shared)
    review_id = h.connection_observation.review_id
    before = values(c)
    adopt(h, review_id, False)
    assert values(c) == before
    adopt(h, review_id)
    assert c.artist_alias_rules == () and c.title_cleanup_rules == ()
    assert c.extraction_rules is extraction and c.naming_configuration.library is shared

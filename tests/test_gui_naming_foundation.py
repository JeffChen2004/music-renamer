"""Manager/application boundaries, deterministic delivery and close checkpoints."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
import gc
import weakref
from uuid import uuid4

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtTest import QSignalSpy

from music_renamer_core import ExecutionResult, RenamePlan, RenamePlanItem, RenameStatus, TransactionOutcome
from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary, MissingNamingLibrary
from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.naming_application import NamingApplicationHost, SelectionPhase
from music_renamer_gui.naming_binding import BindingToken, LoadedNamingBinding, NamingBinding, NamingMode
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_session import (
    NamingSessionError, Operation, Outcome, Resource, StoreFailure, StoreResult, SubmissionRejected,
)
from music_renamer_gui.template_manager import ManagerTerminalNotice, TemplateManagerDialog, TemplateManagerHost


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
        outcome = outcome or (Outcome.READ_ONLY if request.operation is Operation.LOAD
                              else Outcome.NOT_COMMITTED if code else Outcome.COMMITTED)
        result = StoreResult(request, outcome, observation,
            StoreFailure(code, request.operation.value, request.path) if code else None)
        callback(result)
        return result


@pytest.fixture
def foundation(qapp, tmp_path):
    library = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "{title}"),))
    loaded = LoadedNamingLibrary(library, LibraryToken(tmp_path / "library.json", 0, "a" * 64))
    binding = LoadedNamingBinding(NamingBinding(NamingMode.SHARED, str(loaded.token.path), "custom.one"),
        BindingToken(tmp_path / "binding.json", "b" * 64))
    ar, mr = Runner(), Runner()
    current = [True]
    app = NamingApplicationHost(ApplicationController(), binding_path=binding.token.path,
        runner=ar, owner_current=lambda: current[0]() if callable(current[0]) else current[0])
    app.start()
    ar.finish(binding)
    ar.finish(loaded)
    manager = TemplateManagerHost(library_path=loaded.token.path,
        binding_path=tmp_path / "manager-binding.json", runner=mr, protected_template_ids=())
    manager.reload()
    mr.finish(loaded)
    app.register_template_manager(manager)
    yield app, manager, ar, mr, loaded, current
    # Do not leave an active owner/timer or a test callback retained by a runner.
    for runner in (ar, mr):
        runner.calls.clear()
    app.request_close()


def save_notice(foundation, *, code=None, outcome=None, same_values=False):
    app, manager, ar, mr, loaded, _ = foundation
    manager.edit("custom.one", "Updated", "{title}" if same_values else "【{artist}】 {title}")
    manager.save()
    committed = LoadedNamingLibrary(replace(manager.library, revision=1),
                                    LibraryToken(loaded.token.path, 1, "c" * 64))
    result = mr.finish(None if code else committed, code=code, outcome=outcome)
    return ManagerTerminalNotice(manager.owner_id, result), committed


def assert_rejected(app, notice, code):
    before = (app.controller.__dict__.copy(), app.session.state, app.selection_observation)
    with pytest.raises(NamingSessionError) as error:
        app.review_committed_library_change(notice)
    assert error.value.code == code
    assert (app.controller.__dict__, app.session.state, app.selection_observation) == before


@pytest.mark.parametrize("dirty", [False, True])
@pytest.mark.parametrize("same_values", [False, True])
def test_review_uses_own_load_without_adoption(foundation, tmp_path, dirty, same_values):
    app, manager, ar, mr, loaded, _ = foundation
    c = app.controller
    c.select_folder(tmp_path)
    plan = RenamePlan((RenamePlanItem(source_path=tmp_path / "a.opus",
        destination_path=tmp_path / "b.opus", metadata=None, status=RenameStatus.READY),))
    assert c.accept_plan(plan, revision=c.input_revision, naming_generation=c.naming_generation)
    now = datetime.now(timezone.utc)
    undo = ExecutionResult(uuid4(), plan.plan_id, now, now, TransactionOutcome.SUCCEEDED, ())
    c.record_execution_result(undo)
    c.latest_preflight = object()
    if dirty:
        c.set_template_text("working {title}")
    text, revision, active = c.template_text, c.input_revision, c.naming_configuration
    notice, committed = save_notice(foundation, same_values=same_values)
    # Later Manager draft is deliberately unrelated to the Application's read.
    # Review the notice before this edit, since a newer draft obsoletes its notice.
    identity = app.review_committed_library_change(notice)
    manager.edit("custom.one", "Uncommitted", "draft {title}")
    assert ar.calls[-1][0].resource is Resource.LIBRARY
    assert ar.calls[-1][0].operation is Operation.LOAD
    assert len(ar.calls) == 3 and len(mr.calls) == 2
    assert c.naming_readiness is NamingReadiness.PENDING
    assert c.active_plan is None and c.latest_preflight is None
    assert c.undoable_execution is undo
    own_read = replace(committed)  # independently delivered Application observation
    ar.finish(own_read)
    assert app.reviewed_library is own_read
    assert app.selection_observation.intent_id == identity
    assert app.selection_observation.phase is SelectionPhase.REVIEW_READY
    assert c.naming_configuration is active and c.template_text == text
    assert c.input_revision == revision and c.naming_readiness is NamingReadiness.PENDING
    assert app.session.state.binding is active.binding
    assert c.begin_scan() is None and c.begin_preflight() is None
    if dirty:
        with pytest.raises(NamingSessionError, match="dirty_working_text"):
            app.adopt_selection_sources(identity)
    else:
        app.adopt_selection_sources(identity)
        assert c.naming_configuration.library is own_read
        assert c.naming_readiness is NamingReadiness.SHARED_READY
    assert all(call[0].operation is Operation.LOAD for call in ar.calls)


@pytest.mark.parametrize("kind", ["missing", "missing_id", "invalid_document", "permission_denied"])
def test_review_fail_closed(foundation, kind):
    app, _, ar, _, loaded, _ = foundation
    notice, committed = save_notice(foundation)
    app.review_committed_library_change(notice)
    if kind == "missing":
        ar.finish(MissingNamingLibrary(loaded.token.path))
    elif kind == "missing_id":
        ar.finish(LoadedNamingLibrary(replace(committed.library, templates=()), committed.token))
    else:
        ar.finish(code=kind)
    assert app.controller.naming_readiness is NamingReadiness.BLOCKED
    assert app.reviewed_library is None
    assert len(ar.calls) == 3


@pytest.mark.parametrize("kind", ["foreign", "forged", "generation", "resource", "duplicate", "manager_draft"])
def test_untrusted_or_obsolete_notice_cannot_change_controller(foundation, kind):
    app, manager, ar, _, _, _ = foundation
    notice, _ = save_notice(foundation)
    code = "manager_notice_untrusted"
    if kind == "foreign":
        notice = replace(notice, owner_id=uuid4())
    elif kind == "forged":
        notice = replace(notice, result=replace(notice.result))
    elif kind == "generation":
        app.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new source")
        code = "manager_context_obsolete"
    elif kind == "resource":
        app.session.set_binding_draft(NamingBinding(NamingMode.SHARED,
            str(notice.path.parent / "other.json"), "custom.one"))
        code = "manager_context_obsolete"
    elif kind == "manager_draft":
        manager.edit("custom.one", "Later", "later {title}")
    else:
        app.review_committed_library_change(notice)
        ar.finish(notice.result.observation)
    calls = len(ar.calls)
    assert_rejected(app, notice, code)
    assert len(ar.calls) == calls


@pytest.mark.parametrize("code,outcome", [("stale_save", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN), ("cancelled_before_commit", Outcome.NOT_COMMITTED)])
def test_unknown_and_stale_never_claim_commit(foundation, code, outcome):
    app, manager, ar, mr, _, _ = foundation
    notice, _ = save_notice(foundation, code=code, outcome=outcome)
    assert not notice.confirmed_committed and notice.outcome is outcome
    assert_rejected(app, notice, "manager_commit_required")
    assert len(ar.calls) == 2
    if code in ("stale_save", "commit_outcome_unknown"):
        manager.reload()
        assert mr.calls[-1][0].operation is Operation.LOAD
        assert mr.calls[-1][0].reconciliation
        mr.finish(foundation[4])
        assert manager.session.state.reconciliations[0].result is notice.result


@pytest.mark.parametrize("obsolete", ["revision", "generation", "owner", "session"])
def test_obsolete_review_terminal_only_records_own_result(foundation, obsolete):
    app, _, ar, _, _, current = foundation
    notice, committed = save_notice(foundation)
    app.review_committed_library_change(notice)
    if obsolete == "revision":
        app.controller.set_template_text("new input {title}")
    elif obsolete == "generation":
        app.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new gate")
    elif obsolete == "owner":
        current[0] = False
    else:
        app.session.set_binding_draft(app.session.state.binding.binding)
    before = app.controller.__dict__.copy()
    result = ar.finish(committed)
    assert app.last_result is result and app.session.state.outcomes[-1] is result
    assert app.session.state.pending is None
    assert app.selection_observation.phase is SelectionPhase.OBSOLETE
    assert app.controller.__dict__ == before and app.reviewed_library is None
    assert len(ar.calls) == 3
    assert app.receive(result) is False


def test_registration_cannot_retroactively_authorize_notice(foundation):
    app, manager, _, _, _, _ = foundation
    notice, _ = save_notice(foundation)
    app.register_template_manager(manager)
    assert_rejected(app, notice, "manager_notice_untrusted")


def test_terminal_signal_is_owned_and_duplicate_delivery_is_ignored(foundation):
    app, manager, _, mr, _, _ = foundation
    seen = []
    manager.terminal.connect(seen.append)
    notice, _ = save_notice(foundation)
    assert len(seen) == 1 and manager.owns_terminal_notice(seen[0])
    assert seen[0].result is notice.result
    mr.calls[-1][2](notice.result)
    assert len(seen) == 1
    with pytest.raises(FrozenInstanceError):
        seen[0].owner_id = uuid4()


def test_successive_commits_require_new_review_not_old_adoption(foundation):
    app, manager, ar, mr, _, _ = foundation
    notice, committed = save_notice(foundation)
    first = app.review_committed_library_change(notice)
    ar.finish(committed)
    manager.edit("custom.one", "Again", "second {title}")
    manager.save()
    assert app.reviewed_library is None
    second_library = LoadedNamingLibrary(replace(manager.library, revision=2),
        LibraryToken(notice.path, 2, "d" * 64))
    result = mr.finish(second_library)
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        app.adopt_selection_sources(first)
    second = app.review_committed_library_change(ManagerTerminalNotice(manager.owner_id, result))
    assert second != first
    ar.finish(second_library)
    assert app.controller.naming_readiness is NamingReadiness.PENDING
    app.adopt_selection_sources(second)
    assert app.controller.template_text == "second {title}"
    assert len(ar.calls) == 4  # Binding LOAD, startup Library LOAD, two reviews


def test_later_unknown_cannot_adopt_earlier_confirmed_review(foundation):
    app, manager, ar, mr, _, _ = foundation
    notice, committed = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    ar.finish(committed)
    manager.edit("custom.one", "Maybe committed", "maybe {title}")
    manager.save()
    result = mr.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    assert result.outcome is Outcome.UNKNOWN and app.reviewed_library is None
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        app.adopt_selection_sources(identity)
    assert app.controller.naming_readiness is NamingReadiness.PENDING


def test_review_submission_failure_releases_admission(foundation):
    app, _, ar, _, _, _ = foundation
    notice, _ = save_notice(foundation)
    ar.reject = True
    app.review_committed_library_change(notice)
    assert app.session.state.pending is None
    assert app.last_result.failure.code == "submission_failed"
    assert app.selection_owner_available
    assert app.controller.naming_readiness is NamingReadiness.BLOCKED
    assert len(ar.calls) == 2 and app.request_close()


def test_foreign_review_result_cannot_clear_owned_request(foundation):
    app, _, ar, _, _, _ = foundation
    notice, committed = save_notice(foundation)
    app.review_committed_library_change(notice)
    request = app.session.state.pending
    foreign = StoreResult(replace(request, operation_id=uuid4()), Outcome.READ_ONLY, committed)
    assert app.receive(foreign) is False and app.session.state.pending is request
    ar.finish(committed)
    assert app.reviewed_library is committed


def test_sync_terminal_close_seals_before_any_new_save(foundation):
    app, manager, _, mr, _, _ = foundation
    results = []

    def close(notice):
        assert manager.owns_terminal_notice(notice)
        results.append(commit_naming_close(app.close_preflight(), manager.close_preflight()))
        with pytest.raises(NamingSessionError, match="owner_unavailable"):
            manager.save()

    manager.terminal.connect(close)
    notice, _ = save_notice(foundation)
    assert results == [True] and len(mr.calls) == 2
    assert manager.terminal_notices[-1].result is notice.result


def test_manager_pending_callback_retains_owner_to_terminal(qapp, tmp_path):
    runner = Runner()
    manager = TemplateManagerHost(library_path=tmp_path / "library.json",
        binding_path=tmp_path / "binding.json", runner=runner)
    destroyed = QSignalSpy(manager.destroyed)
    manager.reload()
    reference = weakref.ref(manager)
    del manager
    gc.collect()
    assert reference() is not None and destroyed.count() == 0
    runner.finish(MissingNamingLibrary(tmp_path / "library.json"))
    assert reference().session.state.pending is None
    runner.calls.clear()
    gc.collect()
    assert reference() is None and destroyed.count() == 1


def test_sync_notice_review_and_close_cannot_dispatch_after_close(foundation):
    app, manager, ar, _, _, _ = foundation
    manager.terminal.connect(app.review_committed_library_change)
    close_results = []
    app.changed.connect(lambda: close_results.append(app.request_close()))
    save_notice(foundation)
    assert close_results and not any(close_results)
    assert len(ar.calls) == 2 and app.session.state.pending is None
    assert app.controller.naming_readiness is NamingReadiness.BLOCKED


@pytest.mark.parametrize("dirty_kind", ["form", "draft"])
def test_dirty_manager_veto_does_not_close_other_owner(foundation, qtbot, dirty_kind):
    app, manager, _, _, _, _ = foundation
    dialog = TemplateManagerDialog(manager, ask=lambda _: False)
    qtbot.addWidget(dialog)
    if dirty_kind == "form":
        dialog.name_edit.setText("Unsaved")
    else:
        manager.edit("custom.one", "Draft", "{title}")
    assert not commit_naming_close(app.close_preflight(), dialog.close_preflight())
    assert app.selection_owner_available
    assert manager.close_preflight().draft_dirty is (dirty_kind == "draft")
    assert app.request_template_selection("custom.one")
    foundation[2].finish(app.session.state.binding)
    foundation[2].finish(foundation[4])
    manager.edit("custom.one", "Still editable", "{title}")


def test_pending_close_cancels_without_rewriting_committed_outcome(foundation):
    app, manager, _, mr, loaded, _ = foundation
    manager.edit("custom.one", "Changed", "{title}")
    manager.save()
    assert not commit_naming_close(app.close_preflight(), manager.close_preflight())
    assert app.selection_owner_available and mr.calls[-1][1].is_set()
    committed = replace(loaded, library=replace(manager.library, revision=1),
                        token=replace(loaded.token, revision=1))
    result = mr.finish(committed)
    assert result.outcome is Outcome.COMMITTED
    assert manager.terminal_notices[-1].confirmed_committed
    assert commit_naming_close(app.close_preflight(), manager.close_preflight())
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        manager.save()
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        app.request_template_selection("custom.one")


def test_unknown_survives_dialog_close_and_requires_independent_exit_consent(foundation, qtbot):
    app, manager, _, _, _, _ = foundation
    notice, _ = save_notice(foundation, code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    dialog = TemplateManagerDialog(manager, ask=lambda _: True)
    qtbot.addWidget(dialog)
    dialog.reject()
    assert manager.session.state.reconciliations[0].result is notice.result
    assert manager.close_preflight().unresolved
    assert not commit_naming_close(app.close_preflight(), manager.close_preflight())
    assert app.selection_owner_available
    assert commit_naming_close(app.close_preflight(), manager.close_preflight(), allow_unresolved=True)
    assert manager.session.state.reconciliations[0].result.outcome is Outcome.UNKNOWN


@pytest.mark.parametrize("change", ["dirty", "pending", "input", "forged_flags"])
def test_close_requires_fresh_complete_checkpoints(foundation, change):
    app, manager, _, mr, _, _ = foundation
    ac, mc = app.close_preflight(), manager.close_preflight()
    if change == "dirty":
        manager.edit("custom.one", "New", "{title}")
    elif change == "pending":
        manager.reload()
    elif change == "input":
        app.controller.set_template_text("working {title}")
    else:
        manager.edit("custom.one", "New", "{title}")
        mc = replace(manager.close_preflight(), draft_dirty=False)
    assert not commit_naming_close(ac, mc)
    assert app.selection_owner_available
    if change == "pending":
        mr.finish(foundation[4])


def test_media_busy_review_is_readonly_but_close_vetoes(foundation):
    app, manager, ar, _, _, _ = foundation
    notice, committed = save_notice(foundation)
    app.controller.busy_task = BusyTask.RENAMING
    assert not commit_naming_close(app.close_preflight(), manager.close_preflight())
    app.review_committed_library_change(notice)
    ar.finish(committed)
    assert app.reviewed_library is committed
    assert app.controller.busy_task is BusyTask.RENAMING
    assert app.controller.naming_readiness is NamingReadiness.PENDING
    with pytest.raises(NamingSessionError, match="media_busy"):
        app.adopt_selection_sources(app.selection_observation.intent_id)
    app.controller.busy_task = BusyTask.NONE


def test_existing_selection_review_media_busy_policy_unchanged(foundation):
    app, _, ar, _, _, _ = foundation
    active = app.controller.naming_configuration
    app.reload_selection_sources()
    app.controller.busy_task = BusyTask.RENAMING
    ar.finish(active.binding)
    assert app.controller.naming_readiness is NamingReadiness.BLOCKED
    assert app.selection_observation.failure.code == "media_busy"
    assert app.controller.naming_configuration is active
    assert len(ar.calls) == 3  # no successor Library LOAD for the old API
    app.controller.busy_task = BusyTask.NONE


def test_close_preflight_does_not_retain_dialog_or_host(qapp, tmp_path):
    manager = TemplateManagerHost(library_path=tmp_path / "library.json",
        binding_path=tmp_path / "binding.json", runner=Runner())
    dialog = TemplateManagerDialog(manager)  # default ask, no pytest-qt disposal
    dialog_destroyed, host_destroyed = QSignalSpy(dialog.destroyed), QSignalSpy(manager.destroyed)
    check = dialog.close_preflight()
    dialog_ref, host_ref = weakref.ref(dialog), weakref.ref(manager)
    dialog.reject()
    del dialog
    gc.collect()
    assert dialog_ref() is None and dialog_destroyed.count() == 1
    assert not commit_naming_close(check)
    del manager
    gc.collect()
    assert host_ref() is None and host_destroyed.count() == 1


class CloseNotification(QObject):
    trigger = Signal()


@pytest.mark.parametrize("reverse", [False, True])
def test_close_reserves_all_owners_before_reentrant_save_or_selection(foundation, reverse):
    app, manager, ar, mr, _, current = foundation
    manager.use_loaded_library()  # legal clean Save candidate, as in the review reproducer
    ac, mc = app.close_preflight(), manager.close_preflight()
    before = (app.controller.__dict__.copy(), app.session.state, manager.session.state)
    changes = (QSignalSpy(app.changed), QSignalSpy(manager.changed))
    notification = CloseNotification()
    errors, acquisition = [], []

    def attempt():
        # First external callback must see *both* reservations already owned.
        assert app._close_reservation is manager._close_reservation is not None
        acquisition.append(tuple(spy.count() for spy in changes))
        for operation in (manager.save, manager.reload,
                          lambda: app.request_template_selection("custom.one")):
            with pytest.raises(NamingSessionError) as error:
                operation()
            errors.append(error.value.code)

    notification.trigger.connect(attempt)
    def callback():
        notification.trigger.emit()
        return True
    current[0] = callback
    assert commit_naming_close(*( (ac, mc) if reverse else (mc, ac) ))
    assert errors == ["busy", "busy", "busy"]
    assert acquisition == [(0, 0)]  # acquisition emitted no notification
    assert len(ar.calls) == 2 and len(mr.calls) == 1
    assert (app.controller.__dict__, app.session.state, manager.session.state) == before
    assert app._close_reservation is manager._close_reservation is None
    assert app.session.state.pending is manager.session.state.pending is None
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        manager.save()
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        app.request_template_selection("custom.one")


@pytest.mark.parametrize("kind", ["veto", "exception"])
@pytest.mark.parametrize("reverse", [False, True])
def test_close_reservation_veto_and_exception_restore_admission(foundation, kind, reverse):
    app, manager, ar, mr, loaded, current = foundation
    manager.use_loaded_library()
    ac, mc = app.close_preflight(), manager.close_preflight()
    before = app.controller.__dict__.copy()

    def callback():
        assert app._close_reservation is manager._close_reservation is not None
        if kind == "exception":
            raise RuntimeError("ownership validation failed")
        return False

    current[0] = callback
    checks = (ac, mc) if reverse else (mc, ac)
    if kind == "exception":
        with pytest.raises(RuntimeError, match="ownership validation failed"):
            commit_naming_close(*checks)
    else:
        assert not commit_naming_close(*checks)
    current[0] = True
    assert app._close_reservation is manager._close_reservation is None
    assert app.controller.__dict__ == before and app.selection_owner_available
    assert manager.terminal_owner_available
    app.request_template_selection("custom.one")
    ar.finish(app.session.state.binding)
    ar.finish(loaded)
    manager.save()
    mr.finish(LoadedNamingLibrary(replace(loaded.library, revision=1),
        LibraryToken(loaded.token.path, 1, "e" * 64)))
    assert app.session.state.pending is manager.session.state.pending is None


@pytest.mark.parametrize("mutation", ["draft", "form", "media"])
@pytest.mark.parametrize("reverse", [False, True])
def test_close_final_pure_pass_detects_callback_state_change(foundation, qtbot, mutation, reverse):
    app, manager, ar, mr, _, current = foundation
    dialog = TemplateManagerDialog(manager, ask=lambda _: False)
    qtbot.addWidget(dialog)
    ac, mc = app.close_preflight(), dialog.close_preflight()
    calls = []

    def callback():
        calls.append(True)
        if mutation == "draft":
            # Session public edits are observable too, even if a client bypasses
            # the Host admission API. No Store dispatch is performed here.
            manager.session.set_library_draft(manager.library.edit_template(
                "custom.one", display_name="External draft"))
        elif mutation == "form":
            dialog.name_edit.setText("Changed during validation")
        else:
            app.controller.busy_task = BusyTask.RENAMING
        return True

    current[0] = callback
    assert not commit_naming_close(*( (ac, mc) if reverse else (mc, ac) ))
    assert calls == [True]  # final pass never calls the predicate again
    current[0] = True
    assert app._close_reservation is manager._close_reservation is None
    assert app.selection_owner_available and manager.terminal_owner_available
    assert len(ar.calls) == 2 and len(mr.calls) == 1
    app.controller.busy_task = BusyTask.NONE


@pytest.mark.parametrize("veto", [False, True])
def test_nested_close_cannot_steal_or_release_outer_reservation(foundation, veto):
    app, manager, _, _, _, current = foundation
    ac, mc = app.close_preflight(), manager.close_preflight()
    reservations = []

    def callback():
        token = app._close_reservation
        assert token is manager._close_reservation is not None
        assert not commit_naming_close(ac, mc)
        assert not app.request_close()  # standalone Close may not seal an outer owner
        assert token is app._close_reservation is manager._close_reservation
        reservations.append(token)
        return not veto

    current[0] = callback
    assert commit_naming_close(mc, ac) is (not veto)
    assert len(reservations) == 1
    assert app._close_reservation is manager._close_reservation is None
    current[0] = True
    if veto:
        assert app.selection_owner_available and manager.terminal_owner_available
    else:
        assert not app.selection_owner_available and not manager.terminal_owner_available
        assert not commit_naming_close(ac, mc)  # old checkpoints cannot approve again


@pytest.mark.parametrize("outcome", [Outcome.COMMITTED, Outcome.UNKNOWN])
def test_reserved_pending_close_preserves_real_terminal_outcome(foundation, outcome):
    app, manager, _, mr, loaded, _ = foundation
    manager.use_loaded_library()
    manager.save()
    assert not commit_naming_close(manager.close_preflight(), app.close_preflight())
    assert mr.calls[-1][1].is_set()
    assert app._close_reservation is manager._close_reservation is None
    if outcome is Outcome.COMMITTED:
        result = mr.finish(LoadedNamingLibrary(replace(loaded.library, revision=1),
            LibraryToken(loaded.token.path, 1, "e" * 64)))
    else:
        result = mr.finish(code="commit_outcome_unknown", outcome=outcome)
    assert result.outcome is outcome and manager.terminal_notices[-1].result is result
    assert manager.session.state.pending is None and app.selection_owner_available
    if outcome is Outcome.UNKNOWN:
        assert manager.session.state.reconciliations[0].result is result


def test_owner_callback_cannot_seal_then_admit_selection(foundation):
    app, manager, ar, _, _, current = foundation
    ac, mc = app.close_preflight(), manager.close_preflight()
    callback_calls = []

    def callback():
        # During admission (not during commit), a callback can approve close.
        # Use a non-reentrant predicate for the coordinator's own validation.
        current[0] = True
        callback_calls.append(commit_naming_close(ac, mc))
        return True

    current[0] = callback
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        app.request_template_selection("custom.one")
    assert callback_calls == [True] and len(ar.calls) == 2
    assert app.session.state.pending is None


def test_closed_host_cannot_start_late_background_io(qapp, tmp_path):
    runner = Runner()
    app = NamingApplicationHost(ApplicationController(), binding_path=tmp_path / "binding.json", runner=runner)
    assert commit_naming_close(app.close_preflight())
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        app.start()
    assert not runner.calls and app.session.state.pending is None


@pytest.mark.parametrize("outcome", [Outcome.COMMITTED, Outcome.UNKNOWN])
def test_terminal_delivery_during_validation_is_retained_and_vetoes_close(foundation, outcome):
    app, manager, _, mr, loaded, current = foundation
    manager.use_loaded_library()
    manager.save()
    ac, mc = app.close_preflight(), manager.close_preflight()
    results = []

    def callback():
        assert app._close_reservation is manager._close_reservation is not None
        if outcome is Outcome.COMMITTED:
            results.append(mr.finish(LoadedNamingLibrary(replace(loaded.library, revision=1),
                LibraryToken(loaded.token.path, 1, "e" * 64))))
        else:
            results.append(mr.finish(code="commit_outcome_unknown", outcome=outcome))
        return True

    current[0] = callback
    assert not commit_naming_close(mc, ac)
    current[0] = True
    assert len(results) == 1 and results[0].outcome is outcome
    assert manager.session.state.pending is None
    assert manager.session.state.outcomes[-1] is results[0]
    assert app._close_reservation is manager._close_reservation is None
    assert app.selection_owner_available and manager.terminal_owner_available
    if outcome is Outcome.UNKNOWN:
        assert manager.session.state.reconciliations[0].result is results[0]


def test_dialog_close_during_reservation_vetoes_without_discard_or_exception(foundation, qtbot):
    app, manager, _, _, _, current = foundation
    prompts = []
    dialog = TemplateManagerDialog(manager, ask=lambda reason: prompts.append(reason) or True)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.name_edit.setText("Unsaved form")
    ac, mc = app.close_preflight(), dialog.close_preflight()

    def callback():
        assert not dialog.close()
        assert dialog.name_edit.text() == "Unsaved form"
        assert not prompts
        return False

    current[0] = callback
    assert not commit_naming_close(mc, ac)
    current[0] = True
    assert app._close_reservation is manager._close_reservation is None
    assert app.selection_owner_available and manager.terminal_owner_available
    assert dialog.close() and prompts == ["discard"]

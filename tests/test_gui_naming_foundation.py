"""Manager/application boundaries, deterministic delivery and close checkpoints."""

from dataclasses import replace
import gc
import weakref

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtTest import QSignalSpy

from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary, MissingNamingLibrary
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_session import (
    NamingSessionError, Operation, Outcome, StoreFailure, StoreResult, SubmissionRejected,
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
    ar, mr = Runner(), Runner()
    current = [True]
    # The second owner models the independent import reader at the close boundary.
    app = TemplateManagerHost(library_path=tmp_path / "source.json", runner=ar)
    app.controller = ApplicationController()
    app.reload()
    ar.finish(MissingNamingLibrary(app.session.state.library_path))
    ar.calls.clear()
    checkpoint = app._close_checkpoint_current

    def validate(check):
        predicate = current[0]
        return (predicate() if callable(predicate) else predicate) and checkpoint(check)

    app._close_checkpoint_current = validate
    app._close_checkpoint_current_without_callbacks = checkpoint
    manager = TemplateManagerHost(library_path=loaded.token.path, runner=mr)
    manager.reload()
    mr.finish(loaded)
    yield app, manager, ar, mr, loaded, current
    # Do not leave an active owner/timer or a test callback retained by a runner.
    for runner in (ar, mr):
        runner.calls.clear()
    app.session.request_close()


def save_notice(foundation, *, code=None, outcome=None, same_values=False):
    app, manager, ar, mr, loaded, _ = foundation
    manager.edit("custom.one", "Updated", "{title}" if same_values else "【{artist}】 {title}")
    manager.save()
    committed = LoadedNamingLibrary(replace(manager.library, revision=1),
                                    LibraryToken(loaded.token.path, 1, "c" * 64))
    result = mr.finish(None if code else committed, code=code, outcome=outcome)
    return ManagerTerminalNotice(manager.owner_id, result), committed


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
        runner=runner)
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
    assert app.terminal_owner_available
    assert manager.close_preflight().draft_dirty is (dirty_kind == "draft")
    assert app.reload()
    foundation[2].finish(MissingNamingLibrary(app.session.state.library_path))
    manager.edit("custom.one", "Still editable", "{title}")


def test_pending_close_cancels_without_rewriting_committed_outcome(foundation):
    app, manager, _, mr, loaded, _ = foundation
    manager.edit("custom.one", "Changed", "{title}")
    manager.save()
    assert not commit_naming_close(app.close_preflight(), manager.close_preflight())
    assert app.terminal_owner_available and mr.calls[-1][1].is_set()
    committed = replace(loaded, library=replace(manager.library, revision=1),
                        token=replace(loaded.token, revision=1))
    result = mr.finish(committed)
    assert result.outcome is Outcome.COMMITTED
    assert manager.terminal_notices[-1].confirmed_committed
    assert commit_naming_close(app.close_preflight(), manager.close_preflight())
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        manager.save()
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        app.reload()


def test_unknown_survives_dialog_close_and_requires_independent_exit_consent(foundation, qtbot):
    app, manager, _, _, _, _ = foundation
    notice, _ = save_notice(foundation, code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    dialog = TemplateManagerDialog(manager, ask=lambda _: True)
    qtbot.addWidget(dialog)
    dialog.reject()
    assert manager.session.state.reconciliations[0].result is notice.result
    assert manager.close_preflight().unresolved
    assert not commit_naming_close(app.close_preflight(), manager.close_preflight())
    assert app.terminal_owner_available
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
        app.reload()
    else:
        manager.edit("custom.one", "New", "{title}")
        mc = replace(manager.close_preflight(), draft_dirty=False)
    assert not commit_naming_close(ac, mc)
    assert not app._closing
    if change == "pending":
        mr.finish(foundation[4])
    elif change == "input":
        foundation[2].finish(MissingNamingLibrary(app.session.state.library_path))


def test_close_preflight_does_not_retain_dialog_or_host(qapp, tmp_path):
    manager = TemplateManagerHost(library_path=tmp_path / "library.json",
        runner=Runner())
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
def test_close_reserves_all_owners_before_reentrant_save_or_load(foundation, reverse):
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
                          app.reload):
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
    assert len(ar.calls) == 0 and len(mr.calls) == 1
    assert (app.controller.__dict__, app.session.state, manager.session.state) == before
    assert app._close_reservation is manager._close_reservation is None
    assert app.session.state.pending is manager.session.state.pending is None
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        manager.save()
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        app.reload()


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
    assert app.controller.__dict__ == before and app.terminal_owner_available
    assert manager.terminal_owner_available
    app.reload()
    ar.finish(MissingNamingLibrary(app.session.state.library_path))
    manager.save()
    mr.finish(LoadedNamingLibrary(replace(loaded.library, revision=1),
        LibraryToken(loaded.token.path, 1, "e" * 64)))
    assert app.session.state.pending is manager.session.state.pending is None


@pytest.mark.parametrize("mutation", ["draft", "form", "source"])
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
            app.session.set_library_draft(NamingLibrary())
        return True

    current[0] = callback
    assert not commit_naming_close(*( (ac, mc) if reverse else (mc, ac) ))
    assert calls == [True]  # final pass never calls the predicate again
    current[0] = True
    assert app._close_reservation is manager._close_reservation is None
    assert app.terminal_owner_available and manager.terminal_owner_available
    assert len(ar.calls) == 0 and len(mr.calls) == 1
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
        assert token is app._close_reservation is manager._close_reservation
        reservations.append(token)
        return not veto

    current[0] = callback
    assert commit_naming_close(mc, ac) is (not veto)
    assert len(reservations) == 1
    assert app._close_reservation is manager._close_reservation is None
    current[0] = True
    if veto:
        assert app.terminal_owner_available and manager.terminal_owner_available
    else:
        assert not app.terminal_owner_available and not manager.terminal_owner_available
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
    assert manager.session.state.pending is None and app.terminal_owner_available
    if outcome is Outcome.UNKNOWN:
        assert manager.session.state.reconciliations[0].result is result


def test_closed_host_cannot_start_late_background_io(qapp, tmp_path):
    runner = Runner()
    app = TemplateManagerHost(library_path=tmp_path / "library.json", runner=runner)
    assert commit_naming_close(app.close_preflight())
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        app.reload()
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
    assert app.terminal_owner_available and manager.terminal_owner_available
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
    assert app.terminal_owner_available and manager.terminal_owner_available
    assert dialog.close() and prompts == ["discard"]

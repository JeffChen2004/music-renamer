"""Official Window/Host integration; isolated settings and controlled delivery."""

from dataclasses import replace
import gc
import weakref
from uuid import uuid4

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QMessageBox

from music_renamer_core.naming_library import TemplateDefinition
from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore
from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_application import SelectionPhase
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_binding import MissingNamingBinding, NamingBindingStore
from music_renamer_gui.naming_session import Operation, Outcome, StoreFailure, StoreResult
from music_renamer_gui.template_manager import ManagerTerminalNotice
from test_gui_naming_selection import Runner, sources, seed_plan_and_undo
from test_gui_naming_foundation import Runner as ManagerRunner


@pytest.fixture
def integrated(qtbot, tmp_path, monkeypatch):
    binding, library = sources(tmp_path)
    ar, mr = Runner(), ManagerRunner()
    window = MainWindow(ApplicationController(), manager_runner=mr)
    window._confirm_unresolved_exit = lambda: True
    qtbot.addWidget(window)
    window.start_naming_startup(binding_path=binding.token.path, runner=ar)
    ar.finish(binding)
    ar.finish(library)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.No)
    yield window, ar, mr, library
    # Finish owned operations rather than destroy pending receivers in teardown.
    if window.manager_host is not None and window.manager_host.session.state.pending:
        mr.finish(code="cancelled_before_commit" if mr.calls[-1][0].operation is Operation.SAVE else "cancelled_read")
    if window.naming_host.session.state.pending:
        ar.finish(code="cancelled_read")
    if window.manager_dialog is not None:
        window.manager_dialog._ask = lambda _: True
        window.manager_dialog.reject()
    monkeypatch.setattr(window, "_confirm_unresolved_exit", lambda: True)
    window.close()


def open_manager(data):
    window, _, mr, library = data
    window._manager_requested()
    dialog, manager = window.manager_dialog, window.manager_host
    assert dialog is not None
    dialog._ask = lambda _: True
    mr.finish(library)
    return dialog, manager


def commit_manager(data, *, template="new {title}"):
    window, _, mr, library = data
    manager = window.manager_host
    manager.edit("custom.one", "Updated", template)
    manager.save()
    loaded = LoadedNamingLibrary(replace(manager.library, revision=library.library.revision + 1),
        LibraryToken(library.token.path, library.library.revision + 1, "c" * 64))
    result = mr.finish(loaded)
    return result, loaded


def test_entry_single_instance_modal_and_selection_exclusion(integrated):
    window, ar, mr, library = integrated
    assert window.manager_button.isEnabled()
    dialog, manager = open_manager(integrated)
    assert dialog.windowModality() is Qt.WindowModality.WindowModal
    assert dialog.isVisible() and not window.template_selector.isEnabled()
    window._manager_requested()
    assert window.manager_dialog is dialog and len(mr.calls) == 1
    window._template_selection_requested(window.template_selector.findData("custom.two"))
    assert len(ar.calls) == 2
    assert manager.protected_template_ids == ("custom.one",)
    with pytest.raises(RuntimeError, match="selected_template_protected"):
        manager.delete("custom.one")
    dialog.reject()
    assert window.manager_dialog is None and window.manager_host is manager
    assert window.template_selector.isEnabled()


@pytest.mark.parametrize("readiness", [NamingReadiness.PENDING, NamingReadiness.BLOCKED])
def test_entry_readiness_guards(integrated, readiness):
    window, ar, mr, _ = integrated
    window.controller.set_naming_readiness(readiness)
    window.render_state()
    window._manager_requested()
    assert not window.manager_button.isEnabled() and window.manager_host is None and not mr.calls


@pytest.mark.parametrize("busy", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_entry_media_guards(integrated, busy):
    window, _, mr, _ = integrated
    window.controller.set_busy_task(busy)
    window.render_state()
    window._manager_requested()
    assert window.manager_host is None and not mr.calls
    window.controller.set_busy_task(BusyTask.NONE)


def test_legacy_entry_does_not_initialize(qtbot, tmp_path):
    ar, mr = Runner(), ManagerRunner()
    window = MainWindow(ApplicationController(), manager_runner=mr)
    qtbot.addWidget(window)
    window.start_naming_startup(binding_path=tmp_path / "binding.json", runner=ar)
    ar.finish(MissingNamingBinding(tmp_path / "binding.json"))
    window._manager_requested()
    assert window.manager_host is None and not mr.calls
    assert not (tmp_path / "binding.json").exists()
    window.close()


def test_persisted_context_invalidated_disables_all_deletion(integrated):
    window, ar, _, library = integrated
    _, manager = open_manager(integrated)
    window.naming_host.reload_selection_sources()
    old_binding = window.naming_host.session.state.binding
    ar.finish(replace(old_binding, binding=replace(old_binding.binding, selected_template_id="custom.two")))
    ar.finish(library)
    window.render_state()
    assert manager.protected_template_ids is None
    with pytest.raises(RuntimeError, match="selection_context_required"):
        manager.delete("custom.two")


@pytest.mark.parametrize("dirty", [False, True])
@pytest.mark.parametrize("choice", ["adopt", "later", "cancel"])
def test_commit_review_explicit_adoption(integrated, tmp_path, monkeypatch, dirty, choice):
    window, ar, mr, library = integrated
    plan, undo = seed_plan_and_undo(window.controller, tmp_path)
    window.controller.latest_preflight = object()
    if dirty:
        window.template_edit.setText("working {title}")
    text, revision = window.controller.template_text, window.controller.input_revision
    active = window.controller.naming_configuration
    dialog, manager = open_manager(integrated)
    result, new = commit_manager(integrated)
    assert ar.calls[-1][0].operation is Operation.LOAD
    assert window.controller.naming_readiness is NamingReadiness.PENDING
    assert window.controller.active_plan is None and window.controller.latest_preflight is None
    assert window.controller.undoable_execution is undo
    ar.finish(new)
    assert window.naming_host.selection_observation.phase is SelectionPhase.REVIEW_READY
    assert window.controller.naming_configuration is active and window.template_edit.text() == text
    assert not window.rename_button.isEnabled()
    dialog.reject()
    monkeypatch.setattr(window, "_confirm_adoption", lambda is_dirty: choice)
    window._adoption_requested()
    if choice == "adopt":
        assert window.controller.template_text == "new {title}"
        assert window.controller.naming_readiness is NamingReadiness.SHARED_READY
        assert window.controller.naming_configuration.library is new
        assert window.controller.input_revision == revision + 1
    else:
        assert window.controller.naming_configuration is active
        assert window.controller.template_text == text and window.controller.input_revision == revision
        assert window.controller.naming_readiness is NamingReadiness.PENDING
    assert window.controller.undoable_execution is undo
    assert all(call[0].operation is Operation.LOAD for call in ar.calls)


@pytest.mark.parametrize("kind", ["foreign", "duplicate", "obsolete"])
def test_invalid_notice_does_not_reload_or_change_new_controller(integrated, kind):
    window, ar, _, _ = integrated
    open_manager(integrated)
    result, new = commit_manager(integrated)
    ar.finish(new)
    notice = ManagerTerminalNotice(window.manager_host.owner_id, result)
    if kind == "foreign":
        notice = replace(notice, owner_id=uuid4())
    elif kind == "obsolete":
        window.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="newer state")
    before, calls = window.controller.__dict__.copy(), len(ar.calls)
    window._manager_terminal(notice)
    assert window.controller.__dict__ == before and len(ar.calls) == calls


@pytest.mark.parametrize("code,outcome", [("stale_save", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_unknown_stale_are_blocked_and_not_retried(integrated, code, outcome):
    window, ar, mr, _ = integrated
    dialog, manager = open_manager(integrated)
    manager.edit("custom.one", "Draft", "new {title}")
    manager.save()
    result = mr.finish(code=code, outcome=outcome)
    assert manager.last_result is result and result.outcome is outcome
    assert window.controller.naming_readiness is NamingReadiness.BLOCKED
    assert len(ar.calls) == 2 and len(mr.calls) == 2
    assert not window.adopt_button.isEnabled()
    dialog.reject()
    assert manager.session.state.reconciliations
    assert window.manager_dialog is None and not window.template_selector.isEnabled()


@pytest.mark.parametrize("case", ["missing", "missing_id", "permission_denied"])
def test_review_failure_fail_closed(integrated, case):
    window, ar, _, library = integrated
    open_manager(integrated)
    _, loaded = commit_manager(integrated)
    if case == "missing":
        ar.finish(MissingNamingLibrary(library.token.path))
    elif case == "missing_id":
        ar.finish(LoadedNamingLibrary(replace(loaded.library, templates=()), loaded.token))
    else:
        ar.finish(code=case)
    assert window.controller.naming_readiness is NamingReadiness.BLOCKED
    assert not window.adopt_button.isEnabled()


def test_later_save_while_review_pending_uses_bounded_review_intent(integrated):
    window, ar, mr, library = integrated
    open_manager(integrated)
    _, first = commit_manager(integrated)
    manager = window.manager_host
    manager.edit("custom.one", "Second", "second {title}")
    manager.save()
    second = LoadedNamingLibrary(replace(manager.library, revision=2), LibraryToken(library.token.path, 2, "d" * 64))
    mr.finish(second)
    assert len(ar.calls) == 3
    ar.finish(first)
    assert len(ar.calls) == 4 and window.naming_host.session.state.pending is not None
    assert not window.adopt_button.isEnabled()
    ar.finish(second)
    assert window.naming_host.reviewed_library is second


@pytest.mark.parametrize("change", ["revision", "generation", "close"])
def test_adoption_modal_rechecks_owner_and_inputs(integrated, monkeypatch, change):
    window, ar, _, _ = integrated
    window.template_edit.setText("working {title}")
    dialog, _ = open_manager(integrated)
    _, new = commit_manager(integrated)
    ar.finish(new)
    dialog.reject()
    window.show()
    active = window.controller.naming_configuration

    def choose_after_change():
        box = window.findChild(QMessageBox)
        assert box is not None
        if change == "revision":
            window.controller.set_template_text("newer {title}")
        elif change == "generation":
            window.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="newer")
        else:
            assert window.close()
        next(button for button in box.buttons() if button.text() == "放棄工作格式並採用新版").click()

    QTimer.singleShot(0, choose_after_change)
    window._adoption_requested()
    assert window.controller.naming_configuration is active
    assert window.controller.template_text == ("newer {title}" if change == "revision" else "working {title}")
    assert len(ar.calls) == 3


def test_window_close_dirty_veto_does_not_seal_other_host(integrated):
    window, _, _, _ = integrated
    dialog, manager = open_manager(integrated)
    dialog.name_edit.setText("Unsaved")
    dialog._ask = lambda _: False
    assert not window.close()
    assert window.naming_host.selection_owner_available and manager.terminal_owner_available
    assert dialog.name_edit.text() == "Unsaved"


def test_window_close_pending_cancel_and_late_commit(integrated):
    window, ar, mr, library = integrated
    dialog, manager = open_manager(integrated)
    manager.edit("custom.one", "Draft", "new {title}")
    manager.save()
    assert not window.close() and mr.calls[-1][1].is_set()
    assert not window.manager_button.isEnabled()
    loaded = LoadedNamingLibrary(replace(manager.library, revision=1), LibraryToken(library.token.path, 1, "c" * 64))
    result = mr.finish(loaded)
    assert result.outcome is Outcome.COMMITTED
    ar.finish(loaded)
    assert window.naming_host.reviewed_library is loaded
    assert window.close()
    assert window._exit_accepted and manager.session.state.pending is None


def test_closed_dialog_unknown_still_requires_app_exit_warning(integrated, monkeypatch):
    window, _, mr, _ = integrated
    dialog, manager = open_manager(integrated)
    manager.edit("custom.one", "Draft", "{title}")
    manager.save()
    result = mr.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    dialog.reject()
    monkeypatch.setattr(window, "_confirm_unresolved_exit", lambda: False)
    assert not window.close() and manager.terminal_owner_available
    monkeypatch.setattr(window, "_confirm_unresolved_exit", lambda: True)
    assert window.close()
    assert manager.session.state.reconciliations[0].result is result


def test_dialog_native_destroyed_without_losing_host(integrated, qtbot):
    window, _, _, _ = integrated
    dialog, manager = open_manager(integrated)
    destroyed = QSignalSpy(dialog.destroyed)
    reference = weakref.ref(dialog)
    dialog.reject()
    qtbot.waitUntil(lambda: destroyed.count() == 1)
    del dialog
    gc.collect()
    assert reference() is None and window.manager_host is manager


def test_gui_crud_reuses_formal_manager_and_catalog_refresh(integrated):
    window, ar, mr, library = integrated
    dialog, manager = open_manager(integrated)
    dialog.begin_add()
    dialog.name_edit.setText("Custom GUI")
    dialog.template_edit.setText("【{artist}】 {title}")
    assert dialog.apply_form()
    custom = manager.library.templates[-1]
    dialog.copy_selected()
    copied_id = dialog._selected_id
    assert copied_id != custom.id
    dialog.name_edit.setText("Renamed copy")
    assert dialog.apply_form()
    dialog.delete_selected()
    assert all(entry.id != copied_id for entry in manager.library.templates)
    dialog.save()
    committed = LoadedNamingLibrary(replace(manager.library, revision=1), LibraryToken(library.token.path, 1, "c" * 64))
    mr.finish(committed)
    ar.finish(committed)
    assert window.template_selector.findData(custom.id) >= 0
    calls = len(ar.calls)
    window.render_state()
    assert len(ar.calls) == calls and window.controller.naming_readiness is NamingReadiness.PENDING


def test_real_adoption_box_defaults_cancel(integrated):
    window, ar, _, _ = integrated
    dialog, _ = open_manager(integrated)
    _, new = commit_manager(integrated)
    ar.finish(new)
    dialog.reject()
    observed = []

    def cancel():
        box = window.findChild(QMessageBox)
        observed.append(box.defaultButton().text())
        box.defaultButton().click()

    QTimer.singleShot(0, cancel)
    window._adoption_requested()
    assert observed == ["取消"] and window.controller.naming_readiness is NamingReadiness.PENDING


def test_rejected_dirty_adoption_has_zero_partial_mutation(integrated, monkeypatch):
    window, ar, _, _ = integrated
    window.template_edit.setText("working {title}")
    dialog, _ = open_manager(integrated)
    _, new = commit_manager(integrated)
    ar.finish(new)
    dialog.reject()
    before = window.controller.__dict__.copy()

    def fail(*args, **kwargs):
        raise RuntimeError("admission rejected")

    monkeypatch.setattr(window, "_confirm_adoption", lambda _: "adopt")
    monkeypatch.setattr(window.naming_host, "adopt_selection_sources", fail)
    window._adoption_requested()
    assert window.controller.__dict__ == before


def test_native_stores_window_roundtrip(qtbot, tmp_path, monkeypatch):
    binding, library = sources(tmp_path)
    NamingLibraryStore(library.token.path).initialize(library.library)
    NamingBindingStore(binding.token.path).save(binding.binding, MissingNamingBinding(binding.token.path))
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    window.start_naming_startup(binding_path=binding.token.path)
    qtbot.waitUntil(lambda: window.controller.naming_readiness is NamingReadiness.SHARED_READY, timeout=15000)
    window._manager_requested()
    manager, dialog = window.manager_host, window.manager_dialog
    dialog._ask = lambda _: True
    qtbot.waitUntil(lambda: manager.session.state.pending is None, timeout=15000)
    manager.edit("custom.one", "Native edited", "native {title}")
    dialog.save()
    qtbot.waitUntil(lambda: window.naming_host.reviewed_library is not None, timeout=15000)
    assert window.controller.template_text == "{title}"
    loaded = window.naming_host.reviewed_library
    assert loaded.library.resolve_template("custom.one").template == "native {title}"
    dialog.reject()
    monkeypatch.setattr(window, "_confirm_adoption", lambda _: "adopt")
    window._adoption_requested()
    assert window.controller.template_text == "native {title}"
    assert window.controller.naming_readiness is NamingReadiness.SHARED_READY
    assert window.close()


def test_delivery_failure_recovery_does_not_repeat_store_write(integrated, monkeypatch):
    window, ar, mr, library = integrated
    dialog, manager = open_manager(integrated)
    original = manager.session.accept_result

    def fail(result):
        raise RuntimeError("delivery failed")

    monkeypatch.setattr(manager.session, "accept_result", fail)
    manager.edit("custom.one", "Edited", "new {title}")
    manager.save()
    loaded = LoadedNamingLibrary(replace(manager.library, revision=1), LibraryToken(library.token.path, 1, "c" * 64))
    result = mr.finish(loaded)
    assert manager.undelivered_result is result and manager.session.state.pending is not None
    assert len(ar.calls) == 2 and not window.template_selector.isEnabled()
    assert not window.close()
    monkeypatch.setattr(manager.session, "accept_result", original)
    manager.recover_delivery()
    assert manager.last_result is result and result.outcome is Outcome.COMMITTED
    # Close requested cancellation, not proof of non-commit. Recovery verifies
    # the real Manager outcome; the Application still performs its own LOAD.
    assert len(mr.calls) == 2 and len(ar.calls) == 3
    ar.finish(loaded)
    assert window.naming_host.reviewed_library is loaded


def test_new_pending_during_exit_warning_vetoes_without_sealing(integrated, monkeypatch):
    window, _, mr, library = integrated
    dialog, manager = open_manager(integrated)
    manager.edit("custom.one", "Draft", "{title}")
    manager.save()
    mr.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    dialog.reject()

    def warning():
        manager.reload()  # original reconciliation path; no Save retry
        return True

    monkeypatch.setattr(window, "_confirm_unresolved_exit", warning)
    assert not window.close()
    assert mr.calls[-1][0].operation is Operation.LOAD and mr.calls[-1][1].is_set()
    assert window.naming_host.selection_owner_available
    mr.finish(library)
    assert manager.session.state.reconciliations


def test_second_save_after_adoption_is_registered_before_commit(integrated, monkeypatch):
    window, ar, _, _ = integrated
    dialog, _ = open_manager(integrated)
    _, first = commit_manager(integrated)
    ar.finish(first)
    monkeypatch.setattr(window, "_confirm_adoption", lambda _: "adopt")
    window._adoption_requested()
    assert window.controller.naming_ready
    result, second = commit_manager(integrated, template="second {title}")
    assert len(ar.calls) == 4
    ar.finish(second)
    assert window.naming_host.reviewed_library is second
    assert window.controller.template_text == "new {title}"


def test_adoption_notification_can_synchronously_save_next_version(integrated, monkeypatch):
    window, ar, _, _ = integrated
    open_manager(integrated)
    _, first = commit_manager(integrated)
    ar.finish(first)
    subsequent = []

    def save_on_activation():
        if window.controller.naming_ready and not subsequent:
            subsequent.append(True)
            _, loaded = commit_manager(integrated, template="next {title}")
            subsequent.append(loaded)

    window.naming_host.changed.connect(save_on_activation)
    monkeypatch.setattr(window, "_confirm_adoption", lambda _: "adopt")
    window._adoption_requested()
    assert len(ar.calls) == 4
    ar.finish(subsequent[1])
    assert window.naming_host.reviewed_library is subsequent[1]
    assert window.controller.template_text == "new {title}"


def test_obsolete_unknown_notice_does_not_block_new_controller(integrated):
    window, ar, mr, _ = integrated
    _, manager = open_manager(integrated)
    manager.edit("custom.one", "Draft", "new {title}")
    manager.save()
    window.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new owner")
    before = window.controller.__dict__.copy()
    mr.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
    assert window.controller.__dict__ == before
    assert manager.session.state.reconciliations
    assert len(ar.calls) == 2


@pytest.mark.parametrize("kind", ["form", "draft", "unknown"])
@pytest.mark.parametrize("answer", [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No])
def test_real_close_confirmation_vetoes_window_and_dialog_reentry(integrated, qtbot, kind, answer):
    window, ar, mr, _ = integrated
    dialog, manager = open_manager(integrated)
    window.show()
    dialog._ask = None  # Exercise the real default QMessageBox, not a mock.
    if kind == "form":
        dialog.name_edit.setText("Unsaved form")
    elif kind == "draft":
        manager.edit("custom.one", "Unsaved draft", "draft {title}")
    else:
        manager.edit("custom.one", "Unknown", "unknown {title}")
        manager.save()
        result = mr.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
        manager.discard_local_changes()  # Isolate UNKNOWN consent from dirty consent.
    before = (len(ar.calls), len(mr.calls), window.controller.__dict__.copy())
    finished, destroyed = QSignalSpy(dialog.finished), QSignalSpy(dialog.destroyed)
    events, errors = [], []
    discard_calls = []
    original_discard = manager.discard_local_changes

    def discard():
        discard_calls.append(True)
        return original_discard()

    manager.discard_local_changes = discard
    watchdog = QTimer()
    watchdog.setSingleShot(True)

    def timeout():
        errors.append("bounded modal watchdog expired")
        for box in QApplication.topLevelWidgets():
            if isinstance(box, QMessageBox) and box.isVisible():
                box.reject()

    watchdog.timeout.connect(timeout)
    watchdog.start(3000)  # Failure bound only; event sequencing does not use time.

    def during_confirmation():
        box = QApplication.activeModalWidget()
        try:
            assert isinstance(box, QMessageBox) and dialog.close_in_progress
            assert not window.close()
            assert not window._exit_accepted and not window._close_in_progress
            assert window.naming_host.selection_owner_available and manager.terminal_owner_available
            dialog.reject()
            dialog.done(0)
            assert dialog.close_in_progress  # Nested requests cannot release the outer guard.
            assert QApplication.activeModalWidget() is box
            assert sum(isinstance(w, QMessageBox) and w.isVisible()
                       for w in QApplication.topLevelWidgets()) == 1
            assert finished.count() == 0 and not discard_calls
            assert not commit_naming_close(window.naming_host.close_preflight(), dialog.close_preflight())
            events.append("one confirmation; all close attempts vetoed")
        except Exception as error:
            errors.append(error)
        finally:
            box.button(answer).click()

    QTimer.singleShot(0, during_confirmation)
    dialog.reject()
    watchdog.stop()
    assert not errors and len(events) == 1
    assert not dialog.close_in_progress
    assert window.controller.__dict__ == before[2]
    assert (len(ar.calls), len(mr.calls)) == before[:2]
    assert window.naming_host.selection_owner_available and manager.terminal_owner_available
    if kind == "unknown":
        assert manager.last_result is result and result.outcome is Outcome.UNKNOWN
        assert manager.session.state.reconciliations[0].result is result
    if answer is QMessageBox.StandardButton.No:
        assert window.manager_dialog is dialog and dialog.isVisible()
        assert finished.count() == 0 and not discard_calls
        dialog._ask = lambda _: True
        dialog.reject()
    assert finished.count() == 1 and len(discard_calls) == 1
    qtbot.waitUntil(lambda: destroyed.count() == 1)
    assert window.manager_dialog is None
    if kind == "unknown":
        window._confirm_unresolved_exit = lambda: False
        assert not window.close()
        window._confirm_unresolved_exit = lambda: True
    assert window.close()
    assert window._exit_accepted
    with pytest.raises(RuntimeError, match="owner_unavailable"):
        manager.reload()


def test_close_guard_released_on_confirmation_exception(integrated):
    window, _, _, _ = integrated
    dialog, manager = open_manager(integrated)
    dialog.name_edit.setText("Unsaved")

    def fail(_):
        assert dialog.close_in_progress
        raise RuntimeError("confirmation failed")

    dialog._ask = fail
    with pytest.raises(RuntimeError, match="confirmation failed"):
        dialog.reject()
    assert not dialog.close_in_progress and window.manager_dialog is dialog
    assert window.naming_host.selection_owner_available and manager.terminal_owner_available
    dialog._ask = lambda _: True
    dialog.reject()
    assert window.close()


def test_cancelled_close_attempt_invalidates_old_coordinator_checkpoint(integrated):
    window, _, _, _ = integrated
    dialog, _ = open_manager(integrated)
    before_app, before_dialog = window.naming_host.close_preflight(), dialog.close_preflight()
    original_name = dialog.name_edit.text()
    assert not before_dialog.form_dirty and not before_dialog.draft_dirty
    dialog.name_edit.setText("Unsaved")
    dialog._ask = lambda _: False
    dialog.reject()
    dialog.name_edit.setText(original_name)
    assert not dialog.close_in_progress
    assert not dialog.form_dirty
    assert before_dialog != dialog.close_preflight()
    assert not commit_naming_close(before_app, before_dialog, allow_unresolved=True)
    assert window.naming_host.selection_owner_available

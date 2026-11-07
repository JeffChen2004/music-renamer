"""Official Window/Host integration; isolated settings and controlled delivery."""

from dataclasses import replace
import gc
import weakref

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QMessageBox

from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary
from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_session import Operation, Outcome
from test_gui_naming_foundation import Runner as ManagerRunner


@pytest.fixture
def integrated(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "catalog.json"
    catalog = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "{title}"),
                                      TemplateDefinition("custom.two", "Two", "{album}")),
                            default_template_id="custom.one")
    library = LoadedNamingLibrary(catalog, LibraryToken(path, 0, "a" * 64))
    mr = ManagerRunner()
    window = MainWindow(ApplicationController(), manager_runner=mr)
    window._confirm_unresolved_exit = lambda: True
    qtbot.addWidget(window)
    window.start_naming_startup(catalog_path=path)
    mr.finish(library)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.No)
    yield window, mr, mr, library
    if window.manager_host.session.state.pending:
        mr.finish(code="cancelled_before_commit" if mr.calls[-1][0].operation is Operation.SAVE else "cancelled_read")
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
    assert len(ar.calls) == 1
    dialog.reject()
    assert window.manager_dialog is None and window.manager_host is manager
    assert window.template_selector.isEnabled()


def test_slice3_blank_row_survives_media_active_window_close_veto(integrated, monkeypatch):
    window, _, runner, _ = integrated
    monkeypatch.setattr(window.dialog_service, "show_operation_in_progress", lambda *_: None)
    dialog, host = open_manager(integrated)
    dialog.begin_add()
    snapshot = dialog.capture_edit_snapshot()
    config = window.controller.catalog_configuration
    window.controller.set_busy_task(BusyTask.SCANNING)
    assert not window.close()
    assert not host._closing and not window._exit_accepted
    assert dialog.capture_edit_snapshot() == snapshot
    assert len(runner.calls) == 1 and window.controller.catalog_configuration is config
    window.controller.set_busy_task(BusyTask.NONE)
    dialog._ask = lambda _: False
    dialog.reject()
    assert not dialog._close_accepted
    dialog._ask = lambda _: True
    dialog.reject()
    assert window.manager_dialog is None and not host.dirty


@pytest.mark.parametrize("busy", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_entry_media_guards(integrated, busy):
    window, _, mr, _ = integrated
    window.controller.set_busy_task(busy)
    window.render_state()
    window._manager_requested()
    assert window.manager_dialog is None and len(mr.calls) == 1
    window.controller.set_busy_task(BusyTask.NONE)


def test_window_close_dirty_veto_does_not_seal_other_host(integrated):
    window, _, _, _ = integrated
    dialog, manager = open_manager(integrated)
    dialog.name_edit.setText("Unsaved")
    dialog._ask = lambda _: False
    assert not window.close()
    assert window.naming_host.terminal_owner_available and manager.terminal_owner_available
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
    assert window.naming_host.active is loaded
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
    assert window.template_selector.findData(custom.id) >= 0
    calls = len(ar.calls)
    window.render_state()
    assert len(ar.calls) == calls and window.controller.naming_readiness is NamingReadiness.CATALOG_READY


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
    # Recovery accepts the terminal result without dispatching another write or read.
    assert len(mr.calls) == 2
    assert window.naming_host.active is loaded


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
    assert not manager._closing and manager.session.state.pending is not None
    mr.finish(library)
    assert manager.terminal_owner_available
    assert manager.session.state.reconciliations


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
            assert window.naming_host.terminal_owner_available and manager.terminal_owner_available
            dialog.reject()
            dialog.done(0)
            assert dialog.close_in_progress  # Nested requests cannot release the outer guard.
            assert QApplication.activeModalWidget() is box
            assert sum(isinstance(w, QMessageBox) and w.isVisible()
                       for w in QApplication.topLevelWidgets()) == 1
            assert finished.count() == 0 and not discard_calls
            assert not commit_naming_close(dialog.close_preflight())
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
    assert window.naming_host.terminal_owner_available and manager.terminal_owner_available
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
    assert window.naming_host.terminal_owner_available and manager.terminal_owner_available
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
    assert not commit_naming_close(before_dialog, allow_unresolved=True)
    assert window.naming_host.terminal_owner_available


def test_media_busy_close_veto_does_not_seal_idle_catalog(integrated, monkeypatch):
    window, _, runner, library = integrated
    monkeypatch.setattr(window.dialog_service, "show_operation_in_progress", lambda *_: None)
    window.controller.set_busy_task(BusyTask.SCANNING)
    assert not window.close()
    assert window.manager_host.terminal_owner_available
    window.controller.set_busy_task(BusyTask.NONE)
    window.manager_host.reload()
    runner.finish(library)
    assert window.close()

def test_slice2_history_dirty_close_and_pending_late_commit(integrated):
    window, _, runner, library = integrated
    dialog, manager = open_manager(integrated)
    opened = dialog.capture_edit_snapshot()
    dialog.copy_selected()
    copied = dialog._selected_id
    dialog._ask = lambda _: False
    assert not window.close()
    assert manager.terminal_owner_available
    dialog.undo_edit()
    assert dialog.capture_edit_snapshot() == opened
    assert not manager.dirty and not dialog.form_dirty
    dialog.redo_edit()
    assert dialog._selected_id == copied
    dialog.save()
    index = dialog._history_index
    assert not window.close() and runner.calls[-1][1].is_set()
    dialog.undo_edit()
    assert dialog._history_index == index
    committed = LoadedNamingLibrary(replace(manager.library, revision=1),
        LibraryToken(library.token.path, 1, "c" * 64))
    runner.finish(committed)
    assert manager.active is committed and window.controller.catalog_configuration is committed
    assert len(dialog._history) == 1 and not dialog.undo_button.isEnabled()


def test_slice2_history_media_active_veto_and_close_confirmation(integrated, monkeypatch):
    window, _, runner, library = integrated
    dialog, manager = open_manager(integrated)
    dialog.copy_selected()
    snapshot = dialog.capture_edit_snapshot()
    monkeypatch.setattr(window.dialog_service, "show_operation_in_progress", lambda *_: None)
    window.controller.set_busy_task(BusyTask.SCANNING)
    assert not window.close()
    dialog.undo_edit()
    assert dialog.capture_edit_snapshot() == snapshot and manager.terminal_owner_available
    window.controller.set_busy_task(BusyTask.NONE)

    attempts = []
    def refuse(reason):
        attempts.append(dialog.capture_edit_snapshot())
        dialog.undo_edit()  # Modal confirmation must not authorize history restore.
        assert dialog.capture_edit_snapshot() == attempts[-1]
        return False
    dialog._ask = refuse
    assert not window.close()
    assert attempts and manager.terminal_owner_available
    assert len(runner.calls) == 1
    dialog._ask = lambda _: True

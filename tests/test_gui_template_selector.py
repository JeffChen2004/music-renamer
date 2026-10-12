"""Main Window selection uses Host outcomes, not a second persistence path."""

from dataclasses import replace
from uuid import uuid4

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QMessageBox

from music_renamer_core.naming_library_store import LoadedNamingLibrary, NamingLibraryStore
from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_application import SelectionPhase
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, MissingNamingBinding, NamingBindingStore,
)
from music_renamer_gui.naming_session import NamingSessionError, Outcome, StoreResult
from test_gui_naming_selection import Runner, sources, seed_plan_and_undo


@pytest.fixture
def shared_window(qtbot, tmp_path):
    binding, library = sources(tmp_path)
    runner = Runner()
    window = MainWindow(ApplicationController(), alias_settings=object(), title_cleanup_settings=object())
    qtbot.addWidget(window)
    window.start_naming_startup(binding_path=binding.token.path, runner=runner)
    runner.finish(binding)
    runner.finish(library)
    # Selection assertions remain unchanged; unresolved-exit consent is tested
    # independently by the Manager integration suite. pytest-qt closes widgets
    # before generator fixture teardown, so provide cleanup consent now.
    window._confirm_unresolved_exit = lambda: True
    yield window, runner, library
    assert window.naming_host.session.state.pending is None
    window.close()


def choose(window, template_id="custom.two"):
    index = window.template_selector.findData(template_id)
    assert index >= 0
    window.template_selector.setCurrentIndex(index)
    window.template_selector.activated.emit(index)


def test_shared_catalog_ids_and_clean_selection_flow(shared_window, tmp_path):
    window, runner, library = shared_window
    combo = window.template_selector
    assert [combo.itemData(i) for i in range(combo.count())] == [
        "builtin.music-renamer", "builtin.downloader", "custom.one", "custom.two"]
    assert combo.itemText(0) == "內建 · Music Renamer"
    assert combo.itemText(3) == "自訂 · Two"
    assert combo.currentData() == "custom.one" and combo.isEnabled()
    assert not window.alias_button.isEnabled() and not window.title_cleanup_button.isEnabled()
    window._artist_aliases_requested()
    window._title_cleanup_requested()
    assert len(runner.calls) == 2
    plan, undo = seed_plan_and_undo(window.controller, tmp_path)
    revision, generation = window.controller.input_revision, window.controller.naming_generation
    window.render_state()
    # Display text is not identity. Programmatic model refresh restores it.
    combo.setItemText(3, "Different display label")
    choose(window)
    assert len(runner.calls) == 3 and not combo.isEnabled()
    assert combo.currentData() == "custom.one"
    assert "正在保存" in window.template_selection_status.text()
    assert "候選：custom.two" in window.template_selection_status.text()
    assert window.controller.active_plan is None and window.controller.latest_preflight is None
    assert window.controller.undoable_execution is undo
    assert not window.scan_button.isEnabled() and not window.rename_button.isEnabled()
    window._template_selection_requested(3)
    assert len(runner.calls) == 3
    saved = runner.finish()
    assert window.naming_host.selection_observation.committed_save is saved
    assert combo.currentData() == "custom.one" and window.template_edit.text() == "{title}"
    assert "已儲存：custom.two" in window.template_selection_status.text()
    assert "正在重新載入" in window.template_selection_status.text()
    runner.finish(library)
    assert combo.currentData() == "custom.two" and combo.isEnabled()
    assert window.template_edit.text() == "【{artist}】 {title}"
    assert window.controller.undoable_execution is undo
    assert "範本已啟用" in window.template_selection_status.text()
    assert not window.controller.accept_plan(plan, revision=revision, naming_generation=generation)
    assert len(runner.calls) == 4


def test_keyboard_activation_uses_same_host_workflow(shared_window, qtbot):
    window, runner, library = shared_window
    window.show()
    window.template_selector.setFocus()
    qtbot.keyClick(window.template_selector, Qt.Key.Key_Down)
    assert len(runner.calls) == 3
    assert runner.calls[-1][0].candidate.selected_template_id == "custom.two"
    runner.finish()
    runner.finish(library)
    assert window.template_selector.currentData() == "custom.two"


def test_programmatic_refresh_and_same_id_never_save(shared_window):
    window, runner, _ = shared_window
    for _ in range(3):
        window.render_state()
        window.template_selector.setCurrentIndex(3)
        window.render_state()
    choose(window, "custom.one")
    assert len(runner.calls) == 2
    assert window.template_selector.currentData() == "custom.one"


def test_invalid_combo_id_is_rejected_before_dirty_text_discard(shared_window, monkeypatch):
    window, runner, _ = shared_window
    window.template_edit.setText("working {title}")
    window.template_selector.setItemData(3, "custom.absent")
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: pytest.fail("Must validate ID first"))
    window._template_selection_requested(3)
    assert errors == ["missing_template"] and len(runner.calls) == 2
    assert window.template_edit.text() == "working {title}"


@pytest.mark.parametrize("state", [NamingReadiness.PENDING, NamingReadiness.BLOCKED])
def test_readiness_guard_also_rejects_direct_handler(shared_window, state):
    window, runner, _ = shared_window
    window.controller.set_naming_readiness(state)
    window.render_state()
    assert not window.template_selector.isEnabled()
    window._template_selection_requested(3)
    assert len(runner.calls) == 2


@pytest.mark.parametrize("busy", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_media_guard(shared_window, busy):
    window, runner, _ = shared_window
    window.controller.set_busy_task(busy)
    window.render_state()
    assert not window.template_selector.isEnabled()
    window._template_selection_requested(3)
    assert len(runner.calls) == 2
    window.controller.set_busy_task(BusyTask.NONE)


def test_legacy_has_no_selection_or_binding_creation(qtbot, tmp_path):
    runner = Runner()
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    path = tmp_path / "absent" / "binding.json"
    window.start_naming_startup(binding_path=path, runner=runner)
    runner.finish(MissingNamingBinding(path))
    assert not window.template_selector.isEnabled() and window.template_selector.count() == 0
    window._template_selection_requested(0)
    assert len(runner.calls) == 1 and not list(tmp_path.iterdir())
    window.close()


@pytest.mark.parametrize("state", [NamingReadiness.PENDING, NamingReadiness.BLOCKED])
def test_unavailable_host_is_not_presented_as_legacy(qtbot, state):
    controller = ApplicationController()
    controller.set_naming_readiness(state)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    assert "尚未就緒" in window.template_selection_status.text()
    assert not window.template_selector.isEnabled() and window.template_selector.count() == 0
    window._template_selection_requested(0)
    assert controller.naming_readiness is state
    window.close()


@pytest.mark.parametrize("discard", [False, True])
def test_dirty_confirmation_cancel_or_explicit_discard(shared_window, monkeypatch, discard):
    window, runner, library = shared_window
    window.template_edit.setText("working {title}")
    before = window.controller.naming_configuration
    revision = window.controller.input_revision
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: discard)
    choose(window)
    assert window.controller.naming_configuration is before
    if not discard:
        assert len(runner.calls) == 2 and window.template_edit.text() == "working {title}"
        assert window.template_selector.currentData() == "custom.one"
        return
    assert window.template_edit.text() == "{title}"
    assert window.controller.input_revision == revision + 1
    runner.finish()
    runner.finish(library)
    assert window.template_edit.text() == "【{artist}】 {title}"
    assert window.controller.input_revision == revision + 2
    assert window.naming_host.session.state.library is library


def test_real_modal_close_then_discard_preserves_working_text(shared_window):
    window, runner, _ = shared_window
    window.show()
    window.template_edit.setText("working {title}")
    before = dict(vars(window.controller))
    closes = []

    def close_then_discard():
        box = window.findChild(QMessageBox)
        assert box is not None
        closes.append(window.close())
        next(button for button in box.buttons()
             if button.text() == "放棄未保存工作格式").click()

    QTimer.singleShot(0, close_then_discard)
    choose(window)
    assert closes == [True]
    assert vars(window.controller) == before
    assert window.template_edit.text() == "working {title}"
    assert len(runner.calls) == 2 and window.naming_host.session.state.pending is None
    assert window.naming_host.selection_observation.intent_id is None


@pytest.mark.parametrize("new_input", [False, True])
@pytest.mark.parametrize("rejection", ["owner", "readiness"])
def test_sync_rejected_admission_conditionally_restores_only_unchanged_text(shared_window, monkeypatch, new_input, rejection, tmp_path):
    window, runner, _ = shared_window
    window.template_edit.setText("working {title}")
    plan, undo = seed_plan_and_undo(window.controller, tmp_path)
    revision, generation = window.controller.input_revision, window.controller.naming_generation
    original = window.naming_host.request_template_selection
    errors = []

    def reject(template_id):
        if new_input:
            window.controller.set_template_text("new input {title}")
        if rejection == "owner":
            monkeypatch.setattr(window.naming_host, "_owner_current", lambda: False)
        else:
            window.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new source failure")
        return original(template_id)  # Formal Host owner guard rejects before intent.

    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: True)
    monkeypatch.setattr(window.naming_host, "request_template_selection", reject)
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))
    choose(window)
    assert window.template_edit.text() == ("new input {title}" if new_input else "working {title}")
    expected_error = ("owner_unavailable" if rejection == "owner" else
                      "dirty_working_text" if new_input else "shared_not_ready")
    assert errors == [expected_error]  # Preserve formal Host validation order.
    assert len(runner.calls) == 2
    if rejection == "readiness":
        assert window.controller.naming_readiness is NamingReadiness.BLOCKED
        assert window.controller.naming_generation == generation + 1
        assert window.controller.naming_error == "new source failure"
    assert window.naming_host.selection_observation.intent_id is None
    assert window.controller.active_plan is None and window.controller.undoable_execution is undo
    assert not window.controller.accept_plan(plan, revision=revision, naming_generation=generation)
    monkeypatch.setattr(window.naming_host, "request_template_selection", original)


@pytest.mark.parametrize("terminal", ["closed", "disposed"])
def test_readonly_host_availability_rejects_closed_or_disposed_owner(qtbot, tmp_path, terminal):
    from shiboken6 import delete
    from music_renamer_gui.naming_application import NamingApplicationHost

    controller = ApplicationController()
    host = NamingApplicationHost(controller, binding_path=tmp_path / "binding.json", runner=Runner())
    assert host.selection_owner_available
    before = dict(vars(controller))
    if terminal == "closed":
        assert host.request_close()
    else:
        delete(host)
    assert not host.selection_owner_available
    assert vars(controller) == before and not list(tmp_path.iterdir())


@pytest.mark.parametrize("code,outcome", [
    ("permission_denied", Outcome.NOT_COMMITTED), ("stale_binding", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_accepted_dirty_selection_failure_is_not_admission_rollback(shared_window, monkeypatch, code, outcome):
    window, runner, _ = shared_window
    window.template_edit.setText("working {title}")
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: True)
    choose(window)
    assert window.naming_host.selection_observation.intent_id is not None
    runner.finish(code=code, outcome=outcome)
    assert window.template_edit.text() == "{title}"
    assert window.naming_host.session.state.outcomes[-1].outcome is outcome
    assert window.naming_host.selection_observation.active_selected_id == "custom.one"
    assert len(runner.calls) == 3


@pytest.mark.parametrize("failure", ["submission_failed", "accepted_exception", "committed_exception"])
def test_accepted_intent_is_not_rolled_back_by_synchronous_failure(shared_window, monkeypatch, failure):
    window, runner, library = shared_window
    window.template_edit.setText("working {title}")
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: True)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))
    if failure == "submission_failed":
        runner.reject = True
    else:
        original = window.naming_host.request_template_selection

        def accepted_then_error(template_id):
            original(template_id)
            if failure == "committed_exception":
                runner.finish()
            raise NamingSessionError("delivery_error")

        monkeypatch.setattr(window.naming_host, "request_template_selection", accepted_then_error)
    choose(window)
    view = window.naming_host.selection_observation
    assert view.intent_id is not None and window.template_edit.text() == "{title}"
    if failure == "submission_failed":
        assert view.failure.code == "submission_failed" and view.pending is None
        assert not errors and len(runner.calls) == 2
        return
    assert errors == ["delivery_error"]
    if failure == "accepted_exception":
        runner.finish()
    else:
        assert view.committed_save.outcome is Outcome.COMMITTED
    runner.finish(library)
    assert window.template_edit.text() == "【{artist}】 {title}"
    assert window.naming_host.selection_observation.active_selected_id == "custom.two"
    assert len(runner.calls) == 4


@pytest.mark.parametrize("change", ["revision", "generation", "media", "host"])
def test_modal_consent_cannot_discard_newer_inputs(shared_window, monkeypatch, change):
    window, runner, _ = shared_window
    window.template_edit.setText("working {title}")
    host = window.naming_host
    states = []

    def confirm():
        if change == "revision":
            window.controller.set_template_text("new {title}")
        elif change == "generation":
            window.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new source")
        elif change == "media":
            window.controller.set_busy_task(BusyTask.SCANNING)
        else:
            window.naming_host = None
        states.append(window.controller.template_text)
        return True

    monkeypatch.setattr(window, "_confirm_discard_working_text", confirm)
    choose(window)
    assert len(runner.calls) == 2 and window.controller.template_text == states[0]
    window.naming_host = host
    window.controller.set_busy_task(BusyTask.NONE)


@pytest.mark.parametrize("code,outcome", [("stale_binding", Outcome.NOT_COMMITTED),
                                         ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_stale_unknown_display_no_retry(shared_window, code, outcome):
    window, runner, _ = shared_window
    choose(window)
    runner.finish(code=code, outcome=outcome)
    assert not window.template_selector.isEnabled()
    assert window.template_selector.currentData() == "custom.one"
    assert code in window.template_selection_status.text()
    assert "未解決" in window.template_selection_status.text()
    window._template_selection_requested(3)
    assert len(runner.calls) == 3


@pytest.mark.parametrize("failure", ["invalid_document", "missing_id"])
def test_saved_but_activation_unavailable_has_distinct_ids(shared_window, failure):
    window, runner, library = shared_window
    choose(window)
    runner.finish()
    if failure == "missing_id":
        runner.finish(LoadedNamingLibrary(library.library.delete_template("custom.two"), library.token))
    else:
        runner.finish(code=failure)
    text = window.template_selection_status.text()
    assert "已儲存：custom.two" in text and "目前啟用：custom.one" in text
    assert "選取已保存" in text and not window.template_selector.isEnabled()
    assert window.template_selector.currentData() != "custom.two"
    assert window.controller.naming_error == "selection_saved_activation_unavailable"


def test_foreign_duplicate_obsolete_notifications_do_not_show_candidate_as_active(shared_window):
    window, runner, library = shared_window
    host = window.naming_host
    choose(window)
    request = runner.calls[-1][0]
    fake = LoadedNamingBinding(request.candidate, BindingToken(request.path, "e" * 64))
    assert not host.receive(StoreResult(replace(request, operation_id=uuid4()), Outcome.COMMITTED, fake))
    host.changed.emit()
    assert window.template_selector.currentData() == "custom.one"
    saved = runner.finish()
    assert not host.receive(saved)
    window.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new source")
    runner.finish(library)
    host.changed.emit()
    assert window.template_selector.currentData() == "custom.one"
    assert host.selection_observation.phase is SelectionPhase.OBSOLETE
    assert window.controller.naming_error == "new source"
    assert len(runner.calls) == 4


def test_missing_startup_id_has_no_default_fallback(qtbot, tmp_path):
    binding, library = sources(tmp_path)
    runner = Runner()
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    window.start_naming_startup(binding_path=binding.token.path, runner=runner)
    runner.finish(replace(binding, binding=replace(binding.binding, selected_template_id="custom.absent")))
    runner.finish(library)
    assert not window.template_selector.isEnabled() and window.template_selector.currentIndex() == -1
    assert "custom.absent" in window.template_selection_status.text()
    assert window.controller.naming_readiness is NamingReadiness.BLOCKED
    window.close()


def test_selector_admission_close_and_shared_editor_guards(shared_window):
    window, runner, _ = shared_window
    window.show()
    host = window.naming_host
    closed = []

    def close_window():
        if not closed:
            closed.append(None)
            closed[0] = window.close()

    host.changed.connect(close_window)
    choose(window)
    host.changed.disconnect(close_window)
    assert closed == [False] and window.isVisible()
    assert len(runner.calls) == 2 and host.session.state.pending is None
    assert not window.alias_button.isEnabled() and not window.title_cleanup_button.isEnabled()
    window._artist_aliases_requested()
    window._title_cleanup_requested()
    assert len(runner.calls) == 2
    assert window.close()


def test_real_dirty_confirmation_buttons(qtbot):
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)

    def cancel_box():
        box = window.findChild(QMessageBox)
        assert box is not None and box.defaultButton().text() == "取消"
        box.defaultButton().click()

    QTimer.singleShot(0, cancel_box)
    assert not window._confirm_discard_working_text()
    window.close()


def test_native_selector_restart_preserves_id_without_library_write(qtbot, tmp_path):
    binding, library = sources(tmp_path)
    NamingLibraryStore(library.token.path).initialize(library.library)
    store = NamingBindingStore(binding.token.path)
    store.save(binding.binding, store.load())
    before = library.token.path.read_bytes()
    first = MainWindow(ApplicationController())
    qtbot.addWidget(first)
    first.start_naming_startup(binding_path=store.path)
    qtbot.waitUntil(lambda: first.template_selector.isEnabled(), timeout=15000)
    choose(first)
    qtbot.waitUntil(lambda: first.template_selector.currentData() == "custom.two", timeout=15000)
    assert library.token.path.read_bytes() == before
    assert first.close()
    second = MainWindow(ApplicationController())
    qtbot.addWidget(second)
    second.start_naming_startup(binding_path=store.path)
    qtbot.waitUntil(lambda: second.template_selector.isEnabled(), timeout=15000)
    assert second.template_selector.currentData() == "custom.two"
    assert second.template_edit.text() == "【{artist}】 {title}"
    assert second.close()

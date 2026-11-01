"""Presentation uses activated sources, without adding persistence or activation."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_session import NamingSessionError, Outcome
from test_gui_template_selector import shared_window, choose
from test_gui_template_manager_integration import integrated, open_manager, commit_manager
from test_gui_shared_library_dialog import window as connection_window, review as connection_review


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))


def test_legacy_working_format_explains_session_only(qtbot):
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    window.show()
    assert window.working_format_status.isVisible()
    assert "僅本次使用" in window.working_format_status.text()
    assert "下次啟動不會還原" in window.working_format_status.text()
    window.template_edit.setText("working {title}")
    assert "不會自動保存" in window.working_format_status.text()
    assert "與已啟用範本" not in window.working_format_status.text()


@pytest.mark.parametrize("readiness", [NamingReadiness.PENDING, NamingReadiness.BLOCKED])
def test_unactivated_source_never_claims_shared_template(qtbot, readiness):
    controller = ApplicationController(naming_readiness=NamingReadiness.PENDING)
    if readiness is NamingReadiness.BLOCKED:
        controller.set_naming_readiness(readiness, error="source_unavailable")
    window = MainWindow(controller)
    qtbot.addWidget(window)
    assert "共享範本尚未採用" in window.working_format_status.text()
    assert "保存連接不會保存工作格式" in window.working_format_status.text()


def test_shared_ready_explains_manager_capabilities(shared_window):
    window, _, _ = shared_window
    assert window.manager_button.text() == "管理範本與規則…"
    assert "範本／藝人別名／標題清理" in window.naming_status_label.text()
    assert "明確保存 Library" in window.naming_status_label.text()
    assert "本機規則編輯器不可修改共享規則" in window.naming_status_label.text()
    assert "唯讀" not in window.naming_status_label.text()
    assert not window.alias_button.isEnabled() and not window.title_cleanup_button.isEnabled()
    assert "與已啟用範本「One」（custom.one）一致" in window.working_format_status.text()


@pytest.mark.parametrize("text", ["working {title}", "{unknown}", "<b>{title}</b>"])
def test_working_edit_restore_is_not_library_draft(shared_window, text):
    window, runner, _ = shared_window
    controller = window.controller
    active, state, calls = controller.naming_configuration, window.naming_host.session.state, len(runner.calls)
    revision = controller.input_revision
    window.template_edit.setText(text)
    assert "已修改" in window.working_format_status.text()
    assert "不會自動保存至共享範本" in window.working_format_status.text()
    assert window.working_format_status.textFormat() is Qt.TextFormat.PlainText
    window.template_edit.setText("{title}")
    assert "一致" in window.working_format_status.text() and "已修改" not in window.working_format_status.text()
    assert controller.input_revision == revision + 2
    assert controller.naming_configuration is active
    assert window.naming_host.session.state is state and len(runner.calls) == calls


@pytest.mark.parametrize("busy", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_busy_keeps_truthful_status_and_guards(shared_window, busy):
    window, _, _ = shared_window
    window.controller.set_busy_task(busy)
    try:
        window.render_state()
        assert "一致" in window.working_format_status.text()
        assert not window.template_edit.isEnabled() and not window.manager_button.isEnabled()
        assert window.statusBar().currentMessage()
    finally:
        window.controller.set_busy_task(BusyTask.NONE)


def test_blocked_active_source_is_not_reported_ready(shared_window):
    window, _, _ = shared_window
    window.naming_host.block("source_unavailable")
    window.render_state()
    assert "尚未就緒" in window.working_format_status.text()
    assert "上次已啟用範本" in window.working_format_status.text()
    assert "source_unavailable" in window.naming_status_label.text()


def test_render_is_readonly_and_status_adds_no_owner_callback(shared_window, monkeypatch):
    window, runner, _ = shared_window
    before, state, calls = dict(vars(window.controller)), window.naming_host.session.state, len(runner.calls)
    window.render_state()
    window.render_state()
    assert vars(window.controller) == before
    assert window.naming_host.session.state is state and len(runner.calls) == calls
    def forbidden():
        raise AssertionError("Working-format projection must not call external ownership hooks")
    monkeypatch.setattr(window.naming_host, "_owner_current", forbidden)
    window._render_working_format_status()
    monkeypatch.undo()


def test_cancelled_switch_keeps_working_text_status(shared_window, monkeypatch):
    window, runner, _ = shared_window
    window.template_edit.setText("working {title}")
    before, state, calls = dict(vars(window.controller)), window.naming_host.session.state, len(runner.calls)
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: False)
    choose(window)
    assert window.template_edit.text() == "working {title}"
    assert "已修改" in window.working_format_status.text()
    assert vars(window.controller) == before and window.naming_host.session.state is state
    assert len(runner.calls) == calls


def test_rejected_admission_restores_dirty_status(shared_window, monkeypatch):
    window, runner, _ = shared_window
    window.template_edit.setText("working {title}")
    calls = len(runner.calls)
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: True)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    def reject(template_id):
        raise NamingSessionError("owner_unavailable")
    monkeypatch.setattr(window.naming_host, "request_template_selection", reject)
    choose(window)
    assert window.template_edit.text() == "working {title}"
    assert "已修改" in window.working_format_status.text()
    assert len(runner.calls) == calls and window.naming_host.session.state.pending is None


@pytest.mark.parametrize("code,outcome", [
    ("permission_denied", Outcome.NOT_COMMITTED),
    ("stale_binding", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN),
])
def test_accepted_switch_failure_does_not_claim_candidate(shared_window, monkeypatch, code, outcome):
    window, runner, _ = shared_window
    window.template_edit.setText("working {title}")
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: True)
    choose(window)
    # Explicit discard was accepted; failure must not roll that admission back.
    runner.finish(code=code, outcome=outcome)
    assert window.template_edit.text() == "{title}"
    assert "custom.one" in window.working_format_status.text()
    assert "custom.two" not in window.working_format_status.text()
    assert "尚未就緒" in window.working_format_status.text()
    assert code in window.template_selection_status.text()


def test_binding_save_does_not_change_working_template_source(shared_window):
    window, runner, library = shared_window
    choose(window)
    runner.finish()
    assert "custom.one" in window.working_format_status.text()
    assert "custom.two" not in window.working_format_status.text()
    assert "尚未就緒" in window.working_format_status.text()
    runner.finish(library)
    assert "custom.two" in window.working_format_status.text()
    assert "一致" in window.working_format_status.text()


def test_manager_title_rules_draft_and_review_keep_active_source(integrated, monkeypatch):
    window, ar, mr, library = integrated
    dialog, manager = open_manager(integrated)
    assert dialog.windowTitle() == "管理範本與規則"
    assert [dialog.tabs.tabText(i) for i in range(3)] == ["範本", "藝人別名", "標題清理"]
    assert dialog.alias_editor.isEnabled() and dialog.cleanup_editor.isEnabled()
    manager.edit("custom.one", "Updated", "new {title}")
    window.render_state()
    assert manager.dirty and "一致" in window.working_format_status.text()
    assert "Updated" not in window.working_format_status.text()
    _, new = commit_manager(integrated)
    ar.finish(new)
    assert "上次已啟用範本" in window.working_format_status.text()
    assert "一致" in window.working_format_status.text()
    assert "Updated" not in window.working_format_status.text()
    dialog.reject()
    monkeypatch.setattr(window, "_confirm_adoption", lambda dirty: "adopt")
    window._adoption_requested()
    assert window.template_edit.text() == "new {title}"
    assert "Updated" in window.working_format_status.text() and "一致" in window.working_format_status.text()


def test_first_review_is_not_an_activated_template(connection_window, monkeypatch):
    window, _, _ = connection_window
    dialog = connection_review(connection_window, monkeypatch)
    assert window.controller.naming_configuration is None
    assert "共享範本尚未採用" in window.working_format_status.text()
    assert "custom.two" not in window.working_format_status.text()
    assert window.template_edit.text() == "working {title}"
    dialog.adopt_button.click()
    assert "custom.two" in window.working_format_status.text()
    assert "一致" in window.working_format_status.text()

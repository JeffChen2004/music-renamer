"""Presentation uses activated sources, without adding persistence or activation."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from music_renamer_gui.controller import ApplicationController, BusyTask, NamingReadiness
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_session import NamingSessionError, Outcome
from test_gui_template_manager_integration import integrated, open_manager, commit_manager


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))


@pytest.mark.parametrize("readiness", [NamingReadiness.PENDING, NamingReadiness.BLOCKED])
def test_unactivated_source_never_claims_catalog_template(qtbot, readiness):
    controller = ApplicationController(naming_readiness=NamingReadiness.PENDING)
    if readiness is NamingReadiness.BLOCKED:
        controller.set_naming_readiness(readiness, error="source_unavailable")
    window = MainWindow(controller)
    qtbot.addWidget(window)
    assert "命名設定尚未就緒" in window.working_format_status.text()


@pytest.mark.parametrize("text", ["working {title}", "{unknown}", "<b>{title}</b>"])
def test_working_edit_restore_is_not_library_draft(integrated, text):
    window, runner, _, _ = integrated
    controller = window.controller
    active, state, calls = controller.catalog_configuration, window.naming_host.session.state, len(runner.calls)
    revision = controller.input_revision
    window.template_edit.setText(text)
    assert "已暫時修改" in window.working_format_status.text()
    assert "不會自動保存" in window.working_format_status.text()
    assert window.working_format_status.textFormat() is Qt.TextFormat.PlainText
    window.template_edit.setText("{title}")
    assert "一致" in window.working_format_status.text() and "已暫時修改" not in window.working_format_status.text()
    assert controller.input_revision == revision + 2
    assert controller.catalog_configuration is active
    assert window.naming_host.session.state is state and len(runner.calls) == calls


@pytest.mark.parametrize("busy", [BusyTask.SCANNING, BusyTask.PREFLIGHT, BusyTask.RENAMING, BusyTask.UNDOING])
def test_busy_keeps_truthful_status_and_guards(integrated, busy):
    window, _, _, _ = integrated
    window.controller.set_busy_task(busy)
    try:
        window.render_state()
        assert "一致" in window.working_format_status.text()
        assert not window.template_edit.isEnabled() and not window.manager_button.isEnabled()
        assert window.statusBar().currentMessage()
    finally:
        window.controller.set_busy_task(BusyTask.NONE)


def test_render_is_readonly_and_status_adds_no_owner_callback(integrated, monkeypatch):
    window, runner, _, _ = integrated
    before, state, calls = dict(vars(window.controller)), window.naming_host.session.state, len(runner.calls)
    window.render_state()
    window.render_state()
    assert vars(window.controller) == before
    assert window.naming_host.session.state is state and len(runner.calls) == calls


def test_cancelled_switch_keeps_working_text_status(integrated, monkeypatch):
    window, runner, _, _ = integrated
    window.template_edit.setText("working {title}")
    before, state, calls = dict(vars(window.controller)), window.naming_host.session.state, len(runner.calls)
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: False)
    window._template_selection_requested(window.template_selector.findData("custom.two"))
    assert window.template_edit.text() == "working {title}"
    assert "已暫時修改" in window.working_format_status.text()
    assert vars(window.controller) == before and window.naming_host.session.state is state
    assert len(runner.calls) == calls


def test_rejected_admission_restores_dirty_status(integrated, monkeypatch):
    window, runner, _, _ = integrated
    window.template_edit.setText("working {title}")
    calls = len(runner.calls)
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: True)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    def reject(template_id):
        raise NamingSessionError("owner_unavailable")
    monkeypatch.setattr(window.naming_host, "select_default", reject)
    window._template_selection_requested(window.template_selector.findData("custom.two"))
    assert window.template_edit.text() == "working {title}"
    assert "已暫時修改" in window.working_format_status.text()
    assert len(runner.calls) == calls and window.naming_host.session.state.pending is None


@pytest.mark.parametrize("code,outcome", [
    ("permission_denied", Outcome.NOT_COMMITTED),
    ("stale_save", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN),
])
def test_accepted_switch_failure_does_not_claim_candidate(integrated, monkeypatch, code, outcome):
    window, runner, _, _ = integrated
    window.template_edit.setText("working {title}")
    monkeypatch.setattr(window, "_confirm_discard_working_text", lambda: True)
    window._template_selection_requested(window.template_selector.findData("custom.two"))
    runner.finish(code=code, outcome=outcome)
    assert window.template_edit.text() == "working {title}"
    assert "One" in window.working_format_status.text()
    assert "Two" not in window.working_format_status.text()
    assert not window.controller.naming_ready
    assert code in window.naming_status_label.text() or "需核對" in window.naming_status_label.text()


def test_manager_draft_retains_active_source_until_commit(integrated, monkeypatch):
    window, ar, mr, library = integrated
    dialog, manager = open_manager(integrated)
    assert dialog.windowTitle() == "管理命名設定"
    assert [dialog.tabs.tabText(i) for i in range(3)] == ["範本", "藝人別名", "標題清理"]
    assert dialog.alias_editor.isEnabled() and dialog.cleanup_editor.isEnabled()
    manager.edit("custom.one", "Updated", "new {title}")
    window.render_state()
    assert manager.dirty and "一致" in window.working_format_status.text()
    assert "Updated" not in window.working_format_status.text()
    commit_manager(integrated)
    assert window.template_edit.text() == "new {title}"
    assert "Updated" in window.working_format_status.text() and "一致" in window.working_format_status.text()
    dialog.reject()

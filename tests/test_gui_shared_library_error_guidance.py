"""Structured error presentation with real Dialog/Host and controlled terminals."""

import pytest
from PySide6.QtCore import Qt

from music_renamer_gui.naming_session import NamingSessionError, Outcome
from music_renamer_gui.shared_library_dialog import _error_guidance
from test_gui_naming_connection import isolation
from test_gui_shared_library_dialog import window, open_dialog, connect, review
from test_gui_shared_library_initialization import creating
from test_gui_naming_initialization import committed


@pytest.fixture(autouse=True)
def no_store_writes(monkeypatch):
    from music_renamer_core.naming_library_store import NamingLibraryStore
    from music_renamer_gui.naming_binding import NamingBindingStore

    def forbidden(*args, **kwargs):
        raise AssertionError("Presentation must not write a Store")

    monkeypatch.setattr(NamingLibraryStore, "initialize", forbidden)
    monkeypatch.setattr(NamingLibraryStore, "save", forbidden)
    monkeypatch.setattr(NamingBindingStore, "save", forbidden)


@pytest.mark.parametrize("code,reason", [
    ("unsupported_path", "路徑不受支援"),
    ("unsupported_schema", "設定檔版本不受支援"),
    ("permission_denied", "存取權限不足"),
    ("io_error", "檔案讀寫未完成"),
    ("invalid_document", "設定檔內容無效"),
    ("path_unavailable", "無法取得指定路徑"),
    ("cancelled_read", "讀取已取消"),
    ("future_<b>code</b>", "未能辨識"),
])
def test_preview_terminal_reason_and_no_write(window, monkeypatch, code, reason):
    w, runner, source = window
    d = open_dialog(window, monkeypatch)
    d.preview_path(source.token.path)
    terminal = runner.finish(code=code)
    state, before, calls = w.naming_host.session.state, dict(vars(w.controller)), len(runner.calls)
    d.refresh()
    assert code in d.status_label.text() and reason in d.status_label.text()
    assert "Library 預覽讀取" in d.status_label.text()
    assert d.status_label.textFormat() is Qt.TextFormat.PlainText
    assert not d.save_button.isEnabled() and not d.initialize_button.isEnabled()
    assert state.outcomes[-1] is terminal and w.naming_host.session.state is state
    assert vars(w.controller) == before and len(runner.calls) == calls
    assert not source.token.path.exists() and not w.naming_host.session.binding_path.exists()


@pytest.mark.parametrize("code,outcome", [
    ("permission_denied", Outcome.NOT_COMMITTED),
    ("already_exists", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN),
])
def test_initialize_result_uses_own_outcome_and_restart_guidance(window, monkeypatch, code, outcome):
    w, runner, _ = window
    d = creating(window, monkeypatch)
    terminal = runner.finish(code=code, outcome=outcome)
    calls, state = len(runner.calls), w.naming_host.session.state
    assert "Library 建立：" + code in d.status_label.text()
    assert outcome.value.upper() in d.status_label.text()
    assert "重新啟動" in d.status_label.text()
    assert ("可能已寫入" in d.status_label.text()) == (outcome is Outcome.UNKNOWN)
    if outcome is Outcome.NOT_COMMITTED:
        assert "UNKNOWN" not in d.status_label.text()
    else:
        assert "不要再次建立或保存" in d.status_label.text()
    d._initialize()
    assert not d.initialize_button.isEnabled() and len(runner.calls) == calls
    assert w.naming_host.session.state is state
    assert w.naming_host.initialization_observation.result is terminal


@pytest.mark.parametrize("code,outcome", [
    ("io_error", Outcome.NOT_COMMITTED),
    ("stale_binding", Outcome.NOT_COMMITTED),
    ("cancelled_before_commit", Outcome.NOT_COMMITTED),
    ("future_failure", Outcome.UNKNOWN),
])
def test_binding_terminal_outcome_is_not_inferred_from_code(window, monkeypatch, code, outcome):
    w, runner, _ = window
    d = connect(window, monkeypatch)
    terminal = runner.finish(code=code, outcome=outcome)
    state, before, calls = w.naming_host.session.state, dict(vars(w.controller)), len(runner.calls)
    assert "Binding 保存：" + code in d.status_label.text()
    assert outcome.value.upper() in d.status_label.text()
    if outcome is Outcome.UNKNOWN:
        assert "可能已寫入" in d.status_label.text() and "NOT_COMMITTED" not in d.status_label.text()
        assert "核對不證明原提交成功" in d.status_label.text()
    else:
        assert "UNKNOWN" not in d.status_label.text()
    if code == "stale_binding":
        assert "不可覆寫較新的設定" in d.status_label.text()
    if code == "cancelled_before_commit":
        assert "取消請求本身不保證未寫入" in d.status_label.text()
    d._save()
    d._adopt()
    d.refresh()
    assert not d.save_button.isEnabled() and not d.adopt_button.isEnabled()
    assert w.naming_host.session.state is state and state.outcomes[-1] is terminal
    assert vars(w.controller) == before and len(runner.calls) == calls


def test_committed_binding_review_failure_does_not_claim_save_failed(window, monkeypatch):
    w, runner, _ = window
    d = connect(window, monkeypatch)
    committed = runner.finish()
    runner.finish(code="permission_denied")
    assert "來源核對：permission_denied" in d.status_label.text()
    assert "Binding 已確認 COMMITTED" in d.status_label.text()
    assert "NOT_COMMITTED" not in d.status_label.text()
    assert "核對未完成不代表已採用" in d.status_label.text()
    assert w.naming_host.connection_observation.committed_save is committed
    assert w.controller.naming_configuration is None


def test_synchronous_error_persists_only_for_current_source(window, monkeypatch):
    w, runner, source = window
    d = open_dialog(window, monkeypatch)
    calls = len(runner.calls)
    d.preview_path(r"\\server\share\unsupported.json")
    assert "unsupported_path" in d.error_label.text()
    assert "路徑不受支援" in d.error_label.text()
    d.refresh()
    assert "unsupported_path" in d.error_label.text() and len(runner.calls) == calls
    d.preview_path(source.token.path)
    assert not d.error_label.text()
    runner.finish(source)
    assert not d.error_label.text() and "Preview 已確認" in d.status_label.text()


def test_adoption_admission_error_has_no_persistence_claim_and_expires_on_cancel(window, monkeypatch):
    w, runner, _ = window
    d = review(window, monkeypatch)

    def reject(*args, **kwargs):
        raise NamingSessionError("connection_review_required")

    monkeypatch.setattr(w.naming_host, "adopt_library_connection", reject)
    before, state, calls = dict(vars(w.controller)), w.naming_host.session.state, len(runner.calls)
    d.adopt_button.click()
    assert "工作配置採用：connection_review_required" in d.error_label.text()
    assert "不要把保存連接當成已採用" in d.error_label.text()
    assert vars(w.controller) == before and w.naming_host.session.state is state and len(runner.calls) == calls
    d.refresh()
    assert d.error_label.text()
    d.cancel_button.click()
    assert not d.error_label.text()  # Cancellation changes intent even without a new Session result.
    assert "已保存的 Binding 不會撤銷" in d.status_label.text()


def test_same_code_has_operation_specific_safe_next_step():
    initialize = _error_guidance("io_error", "initialize", outcome=Outcome.NOT_COMMITTED)
    binding = _error_guidance("io_error", "binding", outcome=Outcome.NOT_COMMITTED)
    assert "重新啟動後核對指定路徑" in initialize
    assert "重新核對來源" in binding and "Binding" in binding
    assert "UNKNOWN" not in initialize + binding


def test_created_library_child_load_failure_keeps_committed_evidence(window, monkeypatch):
    w, runner, source = window
    d = creating(window, monkeypatch)
    terminal = runner.finish(committed(source.token.path))
    runner.finish(code="io_error")
    assert "Library 已確認 COMMITTED" in d.status_label.text()
    assert "建立後的預覽讀取：io_error" in d.status_label.text()
    assert "已建立的 Library 保留" in d.status_label.text()
    assert "不要重建" in d.status_label.text()
    assert "NOT_COMMITTED" not in d.status_label.text()
    assert w.naming_host.initialization_observation.result is terminal
    assert w.controller.naming_configuration is None


def test_cancelled_binding_save_keeps_real_committed_result(window, monkeypatch):
    w, runner, _ = window
    d = connect(window, monkeypatch)
    d.cancel_button.click()
    terminal = runner.finish()
    assert "Binding 已確認 COMMITTED" in d.status_label.text()
    assert "已保存的 Binding 不會撤銷" in d.status_label.text()
    assert "NOT_COMMITTED" not in d.status_label.text()
    assert w.naming_host.connection_observation.committed_save is terminal
    assert w.controller.naming_configuration is None


def test_unknown_code_and_revision_conflict_fallbacks_are_safe():
    assert "未能辨識" in _error_guidance("future_error", "connection")
    assert "不會自動重送" in _error_guidance("future_error", "connection")
    assert "不可覆寫較新的內容" in _error_guidance("stale_save", "connection")

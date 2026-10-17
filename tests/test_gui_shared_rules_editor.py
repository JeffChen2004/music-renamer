"""Shared working rows and aggregate Manager lifecycle, isolated from user settings."""

from dataclasses import replace
import gc
import weakref

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QMessageBox
from shiboken6 import delete, isValid

from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import NamingLibraryStore
from music_renamer_core.normalization import ArtistAliasRule, TitleCleanupRule, TitleCleanupRuleKind
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_session import Operation, Outcome
from music_renamer_gui.template_manager import TemplateManagerDialog, TemplateManagerHost
from test_gui_template_manager import observed, select, complete, make_host
from test_gui_naming_foundation import Runner
from test_gui_template_manager_integration import integrated, open_manager


def prefix(text):
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text):
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


@pytest.fixture
def editor(qtbot, tmp_path):
    runner = Runner()
    host = make_host(tmp_path, runner)
    library = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "{title}"),),
                            default_template_id="custom.one")
    host.reload()
    loaded = observed(tmp_path / "library.json", library)
    runner.finish(loaded)
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    qtbot.addWidget(dialog)
    dialog.show()
    select(dialog, "custom.one")
    yield host, dialog, runner, loaded
    if host.session.state.pending:
        runner.finish(code="cancelled_before_commit" if host.session.state.pending.operation is Operation.SAVE else "cancelled_read")
    dialog._ask = lambda _: True
    dialog.reject()
    runner.calls.clear()


def add_alias(dialog, source="Raw", target="Artist"):
    widget = dialog.alias_editor
    widget.add_button.click()
    row = widget.table.rowCount() - 1
    widget.table.item(row, 0).setText(source)
    widget.table.item(row, 1).setText(target)


def add_cleanup(dialog, text=" Intro ", kind=TitleCleanupRuleKind.REMOVE_PREFIX):
    widget = dialog.cleanup_editor
    widget.add_button.click()
    row = widget.table.rowCount() - 1
    combo = widget.table.cellWidget(row, 0)
    combo.setCurrentIndex(combo.findData(kind.value))
    widget.table.item(row, 1).setText(text)


def finish_save(host, runner):
    request = runner.calls[-1][0]
    assert request.operation is Operation.SAVE
    loaded = observed(request.path, replace(request.candidate, revision=request.expected.revision + 1))
    runner.finish(loaded)
    return loaded


def test_alias_crud_is_working_rows_until_aggregate_apply(editor):
    host, dialog, runner, loaded = editor
    assert [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())] == ["範本", "藝人別名", "標題清理"]
    add_alias(dialog, "Cafe\u0301", "藝人")
    table = dialog.alias_editor.table
    table.item(0, 1).setText(" 日本語 ")
    add_alias(dialog, "Other", "Other target")
    table.selectRow(1)
    dialog.alias_editor.remove_button.click()
    assert dialog.alias_editor.rules == (ArtistAliasRule("Cafe\u0301", " 日本語 "),)
    assert dialog.form_dirty and host.library is loaded.library and len(runner.calls) == 1
    assert dialog.apply_form()
    assert host.library.artist_aliases == (ArtistAliasRule("Cafe\u0301", " 日本語 "),)
    assert not dialog.form_dirty and host.dirty and len(runner.calls) == 1


def test_cleanup_crud_kind_and_order_preserve_whitespace(editor):
    host, dialog, _, _ = editor
    add_cleanup(dialog, " A ")
    add_cleanup(dialog, " B ", TitleCleanupRuleKind.REMOVE_SUFFIX)
    add_cleanup(dialog, " C ")
    widget = dialog.cleanup_editor
    widget.table.selectRow(2)
    widget.up_button.click()
    assert widget.rules == (prefix(" A "), prefix(" C "), suffix(" B "))
    widget.down_button.click()
    assert widget.rules == (prefix(" A "), suffix(" B "), prefix(" C "))
    widget.table.item(2, 1).setText(" Café ")
    widget.table.selectRow(0)
    widget.remove_button.click()
    assert dialog.apply_form()
    assert host.library.title_cleanup_rules == (suffix(" B "), prefix(" Café "))


@pytest.mark.parametrize("rules,code", [
    ((("A", "B"), ("A", "C")), "duplicate_source"),
    ((("A", "A"),), "self_alias"),
    ((("A", "B"), ("B", "C")), "alias_chain"),
    ((("A", "B"), ("B", "A")), "alias_cycle"),
    (((" \t", "B"),), "invalid_text"),
    ((("A", ""),), "invalid_text"),
])
def test_alias_validation_keeps_all_forms_and_session_unchanged(editor, rules, code):
    host, dialog, runner, _ = editor
    for source, target in rules:
        add_alias(dialog, source, target)
    add_cleanup(dialog)
    dialog.template_edit.setText("valid {artist} - {title}")
    before, generation, calls = host.session.state, dialog._form_generation, len(runner.calls)
    spy = QSignalSpy(host.changed)
    dialog.save()
    assert host.session.state is before and spy.count() == 0 and len(runner.calls) == calls
    assert dialog._form_generation == generation and dialog.form_dirty
    assert code in dialog.status_label.toolTip() or code in dialog.status_label.text()
    assert dialog.template_edit.text() == "valid {artist} - {title}"


def test_duplicate_aliases_unicode_and_case_remain_raw(editor):
    host, dialog, _, _ = editor
    add_alias(dialog, "Cafe\u0301", "藝人")
    add_alias(dialog, "Café", "藝人")
    add_alias(dialog, "RAW", "Upper")
    add_alias(dialog, "raw", "Lower")
    assert dialog.apply_form()
    assert host.library.artist_aliases == (ArtistAliasRule("Cafe\u0301", "藝人"), ArtistAliasRule("Café", "藝人"),
                                          ArtistAliasRule("RAW", "Upper"), ArtistAliasRule("raw", "Lower"))


@pytest.mark.parametrize("texts", [("Café", "Cafe\u0301"), ("",), (" \t",)])
def test_cleanup_invalid_never_partially_applies_template_or_alias(editor, texts):
    host, dialog, runner, _ = editor
    for text in texts:
        add_cleanup(dialog, text)
    add_alias(dialog)
    dialog.name_edit.setText("Rename")
    before, calls = host.session.state, len(runner.calls)
    dialog.save()
    assert host.session.state is before and len(runner.calls) == calls and dialog.form_dirty
    assert "invalid_title_cleanup_rules" in dialog.status_label.text()


def test_invalid_template_preserves_valid_hidden_rules(editor):
    host, dialog, runner, _ = editor
    add_alias(dialog)
    add_cleanup(dialog)
    dialog.template_edit.setText("{not_registered}")
    dialog.tabs.setCurrentIndex(0)
    before = host.session.state
    dialog.save()
    assert host.session.state is before and len(runner.calls) == 1
    assert dialog.alias_editor.rules == (ArtistAliasRule("Raw", "Artist"),)
    assert dialog.cleanup_editor.rules == (prefix(" Intro "),) and dialog.form_dirty


@pytest.mark.parametrize("add_template", [False, True])
def test_mixed_save_once_all_tabs_and_original_token(editor, monkeypatch, add_template):
    host, dialog, runner, loaded = editor
    if add_template:
        dialog.begin_add()
    dialog.name_edit.setText("New definition")
    dialog.template_edit.setText("【{artist}】 {title}")
    add_alias(dialog)
    add_cleanup(dialog)
    dialog.tabs.setCurrentIndex(0)
    original, calls = host.update_forms, []

    def update(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(host, "update_forms", update)
    before = host.session.state
    dialog.save_button.click()
    request = runner.calls[-1][0]
    assert len(calls) == 1 and len(runner.calls) == 2
    assert host.session.state.draft_generation == before.draft_generation + 1
    assert request.expected is loaded.token and request.candidate.revision == 0
    assert request.candidate.artist_aliases == (ArtistAliasRule("Raw", "Artist"),)
    assert request.candidate.title_cleanup_rules == (prefix(" Intro "),)
    assert request.candidate.resolve_template(dialog._selected_id).template == "【{artist}】 {title}"
    assert request.candidate.default_template_id == "custom.one"
    committed = finish_save(host, runner)
    assert host.session.state.library is committed and not host.dirty and not dialog.form_dirty
    assert "未套用至 Controller" in dialog.status_label.text()


def test_template_switch_does_not_discard_hidden_rule_rows(editor):
    host, dialog, _, _ = editor
    add_alias(dialog)
    select(dialog, "builtin.downloader")
    assert dialog.rules_dirty and dialog.form_dirty
    assert dialog.alias_editor.rules == (ArtistAliasRule("Raw", "Artist"),)
    assert dialog.apply_form()
    assert host.library.artist_aliases == dialog.alias_editor.rules
    assert host.library.resolve_template("custom.one").template == "{title}"


def test_clean_reload_syncs_all_forms_without_fake_edits(editor):
    host, dialog, runner, loaded = editor
    before = dialog._form_generation
    spy = QSignalSpy(dialog.alias_editor.changed)
    dialog.reload()
    new = replace(loaded.library.edit_template("custom.one", template="external {title}"), revision=1,
                  artist_aliases=(ArtistAliasRule("New", "Target"),), title_cleanup_rules=(suffix(" 尾端 "),))
    runner.finish(observed(loaded.token.path, new))
    assert dialog.template_edit.text() == "external {title}"
    assert dialog.alias_editor.rules == new.artist_aliases and dialog.cleanup_editor.rules == new.title_cleanup_rules
    assert not dialog.form_dirty and dialog._form_generation == before and spy.count() == 0
    dialog.refresh()
    assert dialog._form_generation == before and spy.count() == 0


@pytest.mark.parametrize("draft", [False, True])
def test_dirty_reload_keeps_rows_original_base_and_requires_explicit_discard(editor, draft):
    host, dialog, runner, loaded = editor
    if draft:
        host.edit("custom.one", "Draft", "draft {title}")
    add_alias(dialog)
    dialog.reload()
    new = replace(loaded.library, revision=1, artist_aliases=(ArtistAliasRule("External", "Artist"),))
    runner.finish(observed(loaded.token.path, new))
    assert dialog.alias_editor.rules == (ArtistAliasRule("Raw", "Artist"),)
    if not draft:
        state = host.session.state
        dialog.save()
        assert host.session.state is state and "reload_required" in dialog.status_label.text()
        assert len(runner.calls) == 2
    else:
        dialog.save()
        assert runner.calls[-1][0].expected is loaded.token
        runner.finish(code="stale_save")
        dialog.reload()  # conflict must be reconciled before explicit adoption
        runner.finish(observed(loaded.token.path, new))
    dialog.use_loaded_library()
    assert not dialog.form_dirty and dialog.alias_editor.rules == new.artist_aliases
    assert host.session.state.library_draft.base_token.revision == 1


@pytest.mark.parametrize("code,outcome", [("stale_save", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN), ("permission_denied", Outcome.NOT_COMMITTED)])
def test_save_failure_preserves_draft_and_never_retries(editor, code, outcome):
    host, dialog, runner, loaded = editor
    add_alias(dialog)
    dialog.save()
    runner.finish(code=code, outcome=outcome)
    assert host.dirty and host.session.state.library_draft.base_token is loaded.token
    assert dialog.alias_editor.rules == (ArtistAliasRule("Raw", "Artist"),)
    assert host.last_result.outcome is outcome and code in dialog.status_label.text()
    calls = len(runner.calls)
    if code in ("stale_save", "commit_outcome_unknown"):
        dialog.save()
        assert len(runner.calls) == calls and host.session.state.reconciliations


@pytest.mark.parametrize("choice", [False, True])
def test_hidden_dirty_close_consent_all_forms(editor, choice):
    host, dialog, runner, _ = editor
    add_alias(dialog)
    add_cleanup(dialog)
    dialog.tabs.setCurrentIndex(0)
    dialog._ask = lambda _: choice
    dialog.reject()
    assert dialog.isVisible() is not choice
    assert dialog.form_dirty is not choice
    assert host.session.state.pending is None and len(runner.calls) == 1


@pytest.mark.parametrize("action", ["reject", "reload", "use_loaded_library"])
def test_dirty_a_to_b_to_a_invalidates_confirmation(editor, action):
    host, dialog, runner, _ = editor
    add_alias(dialog)
    old_state, calls = host.session.state, len(runner.calls)

    def consent(reason):
        cell = dialog.alias_editor.table.item(0, 1)
        cell.setText("Newer")
        cell.setText("Artist")  # same text, different edit generation
        return True

    dialog._ask = consent
    getattr(dialog, action)()
    assert dialog.isVisible() and dialog.form_dirty
    assert host.session.state is old_state and len(runner.calls) == calls
    assert not dialog.close_in_progress


def test_confirmation_source_change_vetoes_discard(editor):
    host, dialog, runner, _ = editor
    add_alias(dialog)

    def consent(reason):
        host.edit("custom.one", "New source", "new {title}")
        return True

    dialog._ask = consent
    dialog.reject()
    assert dialog.isVisible() and dialog.form_dirty and host.dirty
    assert host.library.resolve_template("custom.one").template == "new {title}"
    assert len(runner.calls) == 1


def test_aggregate_checkpoint_includes_rows_generation_and_close_veto(editor):
    host, dialog, _, _ = editor
    old = dialog.close_preflight()
    add_alias(dialog)
    fresh = dialog.close_preflight()
    assert old.form_checkpoint != fresh.form_checkpoint and fresh.form_dirty
    assert not commit_naming_close(fresh)
    assert host.terminal_owner_available


def test_reentrant_changed_edit_is_not_overwritten_or_saved(editor):
    host, dialog, runner, _ = editor
    add_alias(dialog)

    def newer():
        host.changed.disconnect(newer)
        dialog.alias_editor.table.item(0, 1).setText("Newer user input")

    host.changed.connect(newer)
    dialog.save()
    assert len(runner.calls) == 1 and host.session.state.pending is None
    assert host.library.artist_aliases == (ArtistAliasRule("Raw", "Artist"),)
    assert dialog.alias_editor.rules == (ArtistAliasRule("Raw", "Newer user input"),)
    assert dialog.form_dirty and "form_changed" in dialog.status_label.text()


@pytest.mark.parametrize("operation", ["save", "reload"])
def test_pending_close_cancels_and_keeps_terminal_outcome(editor, operation):
    host, dialog, runner, loaded = editor
    add_alias(dialog)
    getattr(dialog, operation)()
    dialog.reject()
    assert dialog.isVisible() and runner.calls[-1][1].is_set()
    if operation == "save":
        committed = finish_save(host, runner)
        assert host.last_result.outcome is Outcome.COMMITTED and host.session.state.library is committed
    else:
        runner.finish(loaded)


def test_real_modal_nested_close_and_window_close_veto(integrated):
    window, _, _, _ = integrated
    dialog, host = open_manager(integrated)
    add_alias(dialog)
    dialog._ask = None
    attempts = []

    def during_modal():
        box = dialog.findChild(QMessageBox)
        try:
            attempts.append((dialog.close_in_progress, window.close()))
            dialog.reject()  # no second prompt or discard
            dialog.alias_editor.table.item(dialog.alias_editor.table.rowCount() - 1, 1).setText("New during modal")
        finally:
            box.button(QMessageBox.StandardButton.Yes).click()

    QTimer.singleShot(0, during_modal)
    try:
        dialog.reject()
        assert attempts == [(True, False)]
        assert dialog.isVisible() and dialog.alias_editor.rules[-1].target == "New during modal"
        assert host.terminal_owner_available and not dialog.close_in_progress
    finally:
        dialog._ask = lambda _: True


def test_confirm_exception_releases_guards(editor):
    _, dialog, _, _ = editor
    add_alias(dialog)

    def fail(reason):
        raise RuntimeError("confirmation failure")

    dialog._ask = fail
    try:
        with pytest.raises(RuntimeError, match="confirmation failure"):
            dialog.reject()
    finally:
        dialog._ask = lambda _: True
    assert not dialog.close_in_progress and dialog.form_dirty and dialog.isVisible()


def test_native_save_reload_restart_without_local_settings(qtbot, tmp_path):
    path = tmp_path / "library.json"
    original = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "{title}"),))
    NamingLibraryStore(path).initialize(original)
    host = make_host(tmp_path)
    complete(qtbot, host, host.reload)
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    qtbot.addWidget(dialog)
    add_alias(dialog, " Cafe\u0301 ", " 藝人 ")
    add_cleanup(dialog, " (終) ", TitleCleanupRuleKind.REMOVE_SUFFIX)
    dialog.save()
    qtbot.waitUntil(lambda: host.session.state.pending is None, timeout=15000)
    assert host.last_result.outcome is Outcome.COMMITTED
    saved = NamingLibraryStore(path).load()
    dialog.reject()
    second = make_host(tmp_path)
    complete(qtbot, second, second.reload)
    restarted = TemplateManagerDialog(second, ask=lambda _: True)
    qtbot.addWidget(restarted)
    assert restarted.alias_editor.rules == saved.library.artist_aliases == (ArtistAliasRule(" Cafe\u0301 ", " 藝人 "),)
    assert restarted.cleanup_editor.rules == (suffix(" (終) "),)
    assert saved.library.templates == original.templates
    assert not (tmp_path / "binding.json").exists()
    assert not (tmp_path / "application-settings.json").exists()
    restarted.reject()


def test_destroyed_dialog_late_result_retains_host_not_widgets(qapp, tmp_path):
    runner = Runner()
    host = make_host(tmp_path, runner)
    host.reload()
    runner.finish(observed(tmp_path / "library.json", NamingLibrary()))
    dialog = TemplateManagerDialog(host)
    reference, destroyed = weakref.ref(dialog), []
    dialog.destroyed.connect(lambda: destroyed.append(True))
    dialog.reject()
    del dialog
    gc.collect()
    assert reference() is None and destroyed == [True]
    host.reload()
    result = runner.finish(observed(tmp_path / "library.json", NamingLibrary()))
    assert host.last_result is result and host.session.state.pending is None
    runner.calls.clear()


def assert_editable_actions(dialog):
    assert dialog.alias_editor.isEnabled() and dialog.cleanup_editor.isEnabled()
    assert dialog.list.isEnabled() and not dialog.name_edit.isReadOnly()
    assert dialog.apply_button.isEnabled() and dialog.save_button.isEnabled()


@pytest.mark.parametrize("action", ["reject", "reload", "use_loaded_library"])
def test_actions_recovery_after_confirmation_veto(editor, action):
    host, dialog, runner, loaded = editor
    add_alias(dialog)
    before, calls = host.session.state, len(runner.calls)

    def consent(reason):
        dialog.alias_editor.table.item(0, 1).setText("New during confirmation")
        assert not dialog.alias_editor.isEnabled()
        return True

    dialog._ask = consent
    getattr(dialog, action)()
    assert dialog.isVisible() and not dialog.close_in_progress and host.terminal_owner_available
    assert host.session.state is before and len(runner.calls) == calls
    assert dialog.alias_editor.rules == (ArtistAliasRule("Raw", "New during confirmation"),)
    assert dialog.form_dirty
    assert_editable_actions(dialog)
    dialog.alias_editor.table.item(0, 1).setText("Further edit")
    dialog.save_button.click()
    assert len(runner.calls) == calls + 1 and runner.calls[-1][0].expected is loaded.token
    committed = finish_save(host, runner)
    assert committed.library.artist_aliases == (ArtistAliasRule("Raw", "Further edit"),)


def test_actions_recovery_after_discard_notification_veto(editor):
    host, dialog, runner, loaded = editor
    add_alias(dialog)
    before, calls = host.session.state, len(runner.calls)

    def newer():
        host.changed.disconnect(newer)
        dialog.alias_editor.table.item(0, 1).setText("New during discard")
        assert not dialog.alias_editor.isEnabled()

    host.changed.connect(newer)
    dialog.reject()
    assert dialog.isVisible() and not dialog.close_in_progress and host.terminal_owner_available
    assert host.session.state.library is loaded and host.session.state.library_draft is None
    assert host.session.state.draft_generation == before.draft_generation + 1
    assert len(runner.calls) == calls and dialog.form_dirty
    assert dialog.alias_editor.rules == (ArtistAliasRule("Raw", "New during discard"),)
    assert_editable_actions(dialog)
    assert dialog.apply_form()
    assert len(runner.calls) == calls
    dialog.save_button.click()
    assert runner.calls[-1][0].expected is loaded.token
    assert finish_save(host, runner).library.artist_aliases == (ArtistAliasRule("Raw", "New during discard"),)


@pytest.mark.parametrize("action", ["reject", "reload", "use_loaded_library"])
def test_actions_recovery_preserves_confirmation_exception(editor, action):
    host, dialog, runner, _ = editor
    add_alias(dialog)
    before, calls = host.session.state, len(runner.calls)
    error = RuntimeError("controlled confirmation exception")

    def fail(reason):
        dialog.alias_editor.table.item(0, 1).setText("Keep newer input")
        assert not dialog.alias_editor.isEnabled()
        raise error

    dialog._ask = fail
    try:
        with pytest.raises(RuntimeError) as caught:
            getattr(dialog, action)()
        assert caught.value is error
    finally:
        dialog._ask = lambda _: True
    assert host.session.state is before and len(runner.calls) == calls
    assert dialog.isVisible() and not dialog.close_in_progress and dialog.form_dirty
    assert dialog.alias_editor.rules[0].target == "Keep newer input"
    assert_editable_actions(dialog)


@pytest.mark.parametrize("operation", ["save", "reload"])
def test_actions_recovery_keeps_pending_disabled(editor, operation):
    host, dialog, runner, loaded = editor
    add_alias(dialog)
    getattr(dialog, operation)()
    request, calls = host.session.state.pending, len(runner.calls)
    dialog.reject()
    assert dialog.isVisible() and not dialog.close_in_progress
    assert host.session.state.pending is request and runner.calls[-1][1].is_set()
    assert len(runner.calls) == calls
    assert not dialog.alias_editor.isEnabled() and not dialog.cleanup_editor.isEnabled()
    assert not dialog.list.isEnabled() and not dialog.save_button.isEnabled()
    if operation == "save":
        finish_save(host, runner)
    else:
        runner.finish(loaded)


def test_actions_recovery_does_not_enable_completed_close_or_sealed_host(qapp, tmp_path):
    runner = Runner()
    host = make_host(tmp_path, runner)
    host.reload()
    runner.finish(observed(tmp_path / "library.json", NamingLibrary()))
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    dialog.show()
    add_alias(dialog)
    dialog.reject()
    assert not dialog.isVisible() and dialog._close_accepted
    assert not dialog.alias_editor.isEnabled() and not dialog.list.isEnabled()
    assert not dialog.save_button.isEnabled()
    assert commit_naming_close(host.close_preflight())
    dialog._confirm("reload")
    assert not host.terminal_owner_available and not dialog.alias_editor.isEnabled()
    assert not dialog.list.isEnabled() and not dialog.save_button.isEnabled()
    assert len(runner.calls) == 1
    delete(dialog)
    sealed_dialog = TemplateManagerDialog(host, ask=lambda _: True)
    sealed_dialog._confirm("reload")
    assert not sealed_dialog.alias_editor.isEnabled() and not sealed_dialog.list.isEnabled()
    assert not sealed_dialog.save_button.isEnabled()
    delete(sealed_dialog)
    runner.calls.clear()


@pytest.mark.parametrize("destroy_owner", [False, True])
def test_actions_recovery_skips_destroyed_qobjects(qapp, tmp_path, destroy_owner):
    runner = Runner()
    host = make_host(tmp_path, runner)
    host.reload()
    loaded = observed(tmp_path / "library.json", NamingLibrary())
    runner.finish(loaded)
    dialog = TemplateManagerDialog(host)
    dialog.show()
    add_alias(dialog)
    controls = (dialog.alias_editor, dialog.cleanup_editor, dialog.list, dialog.save_button)
    destroyed = []
    target = host if destroy_owner else dialog
    target.destroyed.connect(lambda: destroyed.append(True))

    def consent(reason):
        delete(target)
        return True

    dialog._ask = consent
    dialog.reload()
    assert destroyed == [True] and not isValid(target) and len(runner.calls) == 1
    if destroy_owner:
        assert isValid(dialog) and not dialog.close_in_progress
        delete(dialog)
    assert all(not isValid(control) for control in controls)
    runner.calls.clear()


def test_feedback_add_click_explains_empty_add_mode(editor):
    host, dialog, runner, _ = editor
    before = host.session.state
    QTest.mouseClick(dialog.add_button, Qt.MouseButton.LeftButton)
    assert dialog._adding and dialog._selected_id is None
    assert dialog.name_edit.text() == dialog.template_edit.text() == ""
    assert dialog.name_edit.hasFocus()
    assert dialog.name_edit.placeholderText() and "{title}" in dialog.template_edit.placeholderText()
    assert "正在新增自訂範本" in dialog.draft_label.text() and dialog.draft_label.isVisible()
    assert not dialog.apply_button.isEnabled() and not dialog.save_button.isEnabled()
    assert host.session.state is before and len(runner.calls) == 1
    dialog.name_edit.setText("New format")
    dialog.template_edit.setText("【{artist}】 {title}")
    add_alias(dialog)
    checkpoint = dialog._close_form_checkpoint()
    dialog.tabs.setCurrentIndex(1)
    dialog.tabs.setCurrentIndex(2)
    dialog.tabs.setCurrentIndex(0)
    assert dialog._close_form_checkpoint() == checkpoint and dialog.form_dirty
    assert dialog.name_edit.text() == "New format" and dialog.template_edit.text() == "【{artist}】 {title}"


def conflict_feedback(dialog):
    add_alias(dialog, "GUI Conflict Artist", "Artist One")
    add_alias(dialog, "GUI Conflict Artist", "Artist Two")
    dialog.tabs.setCurrentIndex(1)
    QTest.mouseClick(dialog.save_button, Qt.MouseButton.LeftButton)


def test_feedback_conflict_visible_refresh_preserves_atomic_rejection(editor):
    host, dialog, runner, loaded = editor
    add_cleanup(dialog)
    before, calls = host.session.state, len(runner.calls)
    conflict_feedback(dialog)
    message, tooltip = dialog.status_label.text(), dialog.status_label.toolTip()
    assert "來源名稱衝突" in message and "第 2 列" in message
    assert "duplicate_source" in tooltip and dialog.status_label.isVisible()
    for _ in range(2):
        dialog.refresh()
        assert dialog.status_label.text() == message and dialog.status_label.toolTip() == tooltip
    assert host.session.state is before and len(runner.calls) == calls
    assert host.session.state.library is loaded and host.session.state.library_draft is None
    assert dialog.form_dirty and dialog.save_button.isEnabled()


@pytest.mark.parametrize("finish", ["apply", "save"])
def test_feedback_corrected_input_and_success_clear_old_diagnostics(editor, finish):
    host, dialog, runner, loaded = editor
    add_cleanup(dialog)
    conflict_feedback(dialog)
    dialog.alias_editor.table.item(1, 0).setText("GUI Fixed Artist")
    assert "invalid_artist_aliases" not in dialog.status_label.text()
    assert dialog.status_label.toolTip() == ""
    if finish == "apply":
        assert dialog.apply_form()
        assert len(runner.calls) == 1
    else:
        dialog.save_button.click()
        assert runner.calls[-1][0].expected is loaded.token
        committed = finish_save(host, runner)
        assert committed.library.artist_aliases[1].source == "GUI Fixed Artist"
        assert committed.library.title_cleanup_rules == (prefix(" Intro "),)
        assert "未套用至 Controller" in dialog.status_label.text()
    dialog.refresh()
    assert "invalid_artist_aliases" not in dialog.status_label.text() and dialog.status_label.toolTip() == ""


@pytest.mark.parametrize("code", [None, "permission_denied"])
def test_feedback_new_host_result_supersedes_form_error(editor, code):
    host, dialog, runner, loaded = editor
    conflict_feedback(dialog)
    host.reload()  # formal Host IO, not a feedback-triggered operation
    assert "invalid_artist_aliases" not in dialog.status_label.text() and dialog.status_label.toolTip() == ""
    if code is None:
        runner.finish(observed(loaded.token.path, replace(loaded.library, revision=1)))
    else:
        runner.finish(code=code)
    assert "invalid_artist_aliases" not in dialog.status_label.text()
    if code is not None:
        assert "duplicate_source" not in dialog.status_label.toolTip()


@pytest.mark.parametrize("code,outcome", [("stale_save", Outcome.NOT_COMMITTED),
                                         ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_feedback_store_failure_not_masked_after_correcting_form(editor, code, outcome):
    host, dialog, runner, _ = editor
    conflict_feedback(dialog)
    dialog.alias_editor.table.item(1, 0).setText("Fixed")
    dialog.save()
    runner.finish(code=code, outcome=outcome)
    dialog.refresh()
    assert code in dialog.status_label.text() and "duplicate_source" not in dialog.status_label.toolTip()
    assert host.session.state.reconciliations and not dialog.save_button.isEnabled()
    calls = len(runner.calls)
    dialog.save()
    assert len(runner.calls) == calls


def test_feedback_clean_reload_and_selection_do_not_resurrect_old_error(editor):
    host, dialog, runner, loaded = editor
    conflict_feedback(dialog)
    dialog.use_loaded_library()
    assert not dialog.form_dirty and dialog.status_label.toolTip() == ""
    dialog.reload()
    runner.finish(loaded)
    assert dialog.status_label.toolTip() == "" and "invalid_artist_aliases" not in dialog.status_label.text()
    select(dialog, "custom.one")
    assert dialog.status_label.toolTip() == ""


@pytest.mark.parametrize("kind", ["self_alias", "invalid_template", "runtime"])
def test_feedback_fallback_and_exception_paths_remain_usable(editor, monkeypatch, kind):
    host, dialog, runner, _ = editor
    if kind == "self_alias":
        add_alias(dialog, "Same", "Same")
        expected = "invalid_artist_aliases"
    elif kind == "invalid_template":
        dialog.template_edit.setText("{not_a_field}")
        expected = "invalid_template"
    else:
        add_alias(dialog)
        def fail(**kwargs):
            raise RuntimeError("controlled failure")
        monkeypatch.setattr(host, "update_forms", fail)
        expected = "unexpected_error"
    before = host.session.state
    dialog.save()
    assert expected in dialog.status_label.text()
    assert host.session.state is before and len(runner.calls) == 1

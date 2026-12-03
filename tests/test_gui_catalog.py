"""Lean Catalog production wiring; isolated settings, no real media."""
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QLineEdit, QMessageBox

from music_renamer_core import ArtistAliasRule, TitleCleanupRule, TitleCleanupRuleKind, RenamePlan
from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import NamingLibraryStore, MissingNamingLibrary, LoadedNamingLibrary, LibraryToken, NamingLibraryStoreError
from music_renamer_gui.catalog import CatalogHost, CatalogManagerDialog, default_catalog_path
from music_renamer_gui.naming_import import NamingImportReader
from music_renamer_gui.naming_import_preview import NamingImportPreviewDialog
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.controller import ApplicationController, NamingReadiness, BusyTask
from music_renamer_gui.naming_session import Operation, Outcome, StoreResult, StoreFailure, NamingSessionError
from music_renamer_gui.naming_store_runner import execute_store_request
from music_renamer_gui.settings import ApplicationSettingsStore, ApplicationSettings, ExtractionRuleConfig


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        directory = tmp_path / key
        directory.mkdir()
        monkeypatch.setenv(key, str(directory))


class Runner:
    def __init__(self):
        self.calls = []

    def submit(self, request, cancel, callback):
        self.calls.append((request, cancel, callback))

    def deliver(self, observation=None, *, outcome=Outcome.READ_ONLY, code=None):
        request, cancel, callback = self.calls[-1]
        result = StoreResult(request, outcome, observation,
            StoreFailure(code, request.operation.value, request.path) if code else None)
        callback(result)
        return result

    def execute(self):
        request, cancel, callback = self.calls[-1]
        result = execute_store_request(request, cancel)
        callback(result)
        return result


def setup(qtbot, tmp_path, library=None):
    runner = Runner()
    controller = ApplicationController(extraction_rules=ExtractionRuleConfig(True, False),
                                       naming_readiness=NamingReadiness.PENDING)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    path = tmp_path / "catalog.json"
    window.start_naming_startup(catalog_path=path, runner=runner)
    if library is None:
        runner.deliver(MissingNamingLibrary(path))
    else:
        runner.deliver(loaded(path, library))
    return window, controller, runner


def loaded(path, library=None, digest="a"):
    library = library or NamingLibrary()
    return LoadedNamingLibrary(library, LibraryToken(path, library.revision, digest * 64))


def test_missing_setup_cancel_no_io_and_lean_controls(qtbot, tmp_path):
    window, controller, runner = setup(qtbot, tmp_path)
    assert default_catalog_path() == Path(__import__('os').environ['APPDATA']) / 'Music Renamer/naming-settings.json'
    assert controller.naming_readiness is NamingReadiness.BLOCKED
    assert not controller.naming_ready
    assert window.manager_button.text() == "管理命名設定…"
    for name in ('alias_button', 'title_cleanup_button', 'shared_library_button', 'adopt_button'):
        assert not hasattr(window, name)
    assert window.extraction_button.text() == "標題擷取…"
    window._manager_requested()
    dialog = window.manager_dialog
    assert [button.text() for button in dialog.setup_buttons] == ["使用預設設定", "從檔案匯入設定…"]
    dialog.reject()
    assert window.manager_dialog is None
    assert len(runner.calls) == 1 and runner.calls[0][0].operation is Operation.LOAD
    assert not (tmp_path / 'catalog.json').exists()


def test_initialize_save_crud_restart_and_extraction_unchanged(qtbot, tmp_path):
    path = tmp_path / 'catalog.json'
    extraction_path = tmp_path / 'settings.json'
    store = ApplicationSettingsStore(extraction_path)
    store.save(ApplicationSettings(extraction_rules=ExtractionRuleConfig(True, False)))
    original = extraction_path.read_bytes()
    window, controller, runner = setup(qtbot, tmp_path)
    host = window.naming_host
    host.initialize(NamingLibrary())
    assert not controller.naming_ready
    assert runner.execute().outcome is Outcome.COMMITTED
    assert controller.naming_readiness is NamingReadiness.CATALOG_READY
    first = NamingLibraryStore(path).load()
    target = host.copy('builtin.music-renamer', '自訂', new_id='custom.one')
    host.edit(target, '我的範本', '{title} - {artist}')
    host.update_rules(artist_aliases=(ArtistAliasRule('A', '藝人'),),
        title_cleanup_rules=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, '【公式】'),))
    assert controller.artist_alias_rules == ()  # drafts are never effective
    host.save()
    runner.execute()
    host.select_default(target)
    runner.execute()
    assert controller.template_text == '{title} - {artist}'
    assert controller.artist_alias_rules == (ArtistAliasRule('A', '藝人'),)
    assert controller.extraction_rules == ExtractionRuleConfig(True, False)
    assert extraction_path.read_bytes() == original
    raw = path.read_bytes()
    controller.set_template_text('{album}')
    assert path.read_bytes() == raw
    restarted = ApplicationController(extraction_rules=store.load().extraction_rules)
    next_runner = Runner()
    next_host = CatalogHost(restarted, path=path, runner=next_runner)
    next_host.start()
    next_runner.execute()
    assert restarted.template_text == '{title} - {artist}'
    assert restarted.artist_alias_rules == controller.artist_alias_rules
    assert restarted.title_cleanup_rules == controller.title_cleanup_rules
    assert restarted.extraction_rules == controller.extraction_rules
    assert first.library.revision < next_host.active.library.revision
    host.delete(target, replacement_default_id='builtin.music-renamer')
    host.save()
    runner.execute()
    assert host.active.library.default_template_id == 'builtin.music-renamer'
    assert host.active.library.templates == ()


@pytest.mark.parametrize('method', ['edit', 'delete'])
def test_builtin_protected(qtbot, tmp_path, method):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    host = window.naming_host
    before = host.session.state
    with pytest.raises(ValueError):
        host.edit('builtin.music-renamer', 'Changed', '{title}') if method == 'edit' else host.delete('builtin.music-renamer')
    assert host.session.state is before


@pytest.mark.parametrize('code,outcome', [('permission_denied', Outcome.NOT_COMMITTED),
    ('stale_save', Outcome.NOT_COMMITTED), ('commit_outcome_unknown', Outcome.UNKNOWN)])
def test_save_failure_no_activation_no_blind_retry(qtbot, tmp_path, code, outcome):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    host = window.naming_host
    before = controller.catalog_configuration
    host.update_rules(artist_aliases=(ArtistAliasRule('A', 'B'),), title_cleanup_rules=())
    host.save()
    runner.deliver(code=code, outcome=outcome)
    assert controller.catalog_configuration is before
    assert controller.artist_alias_rules == () and not controller.naming_ready
    assert host.dirty
    if code != 'permission_denied':
        with pytest.raises(NamingSessionError):
            host.save()
        host.reload()
        readback = loaded(tmp_path / 'catalog.json', replace(NamingLibrary(), revision=1), digest='b')
        runner.deliver(readback)
        assert controller.catalog_configuration is before and not controller.naming_ready
        assert host.session.state.reconciliations
        host.use_loaded_library()
        assert controller.catalog_configuration == readback and controller.naming_ready
        assert runner.calls[-1][0].operation is Operation.LOAD
        assert any(result.outcome is outcome for result in host.session.state.outcomes)


def test_snapshot_isolation_preview_invalidation_and_no_auto_operations(qtbot, tmp_path):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    host = window.naming_host
    folder = tmp_path / '音樂'
    folder.mkdir()
    controller.select_folder(folder)
    request = controller.begin_scan()
    assert request.normalization.artist_alias_rules == ()
    with pytest.raises(NamingSessionError, match='media_busy'):
        host.update_rules(artist_aliases=(ArtistAliasRule('A', 'B'),), title_cleanup_rules=())
    controller.set_busy_task(BusyTask.NONE)
    revision = controller.input_revision
    controller.active_plan = RenamePlan(())
    host.update_rules(artist_aliases=(ArtistAliasRule('A', 'B'),), title_cleanup_rules=())
    host.save()
    candidate = runner.calls[-1][0].candidate
    runner.deliver(loaded(tmp_path / 'catalog.json', replace(candidate, revision=1)), outcome=Outcome.COMMITTED)
    assert request.normalization.artist_alias_rules == ()
    assert controller.input_revision > revision and controller.active_plan is None
    assert controller.selected_folder == folder and controller.latest_execution is None
    assert controller.latest_undo is None and controller.busy_task is BusyTask.NONE


def test_manager_forms_and_handler_guards(qtbot, tmp_path):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    folder = tmp_path / 'empty'; folder.mkdir()
    controller.select_folder(folder)
    window._manager_requested()
    dialog = window.manager_dialog
    assert dialog.tabs.count() == 3
    assert dialog.windowTitle() == '管理命名設定'
    assert dialog.save_button.text() == '保存變更'
    window._start_scan(); window._rename_requested(); window._undo_requested()
    assert controller.busy_task is BusyTask.NONE
    assert not window.scan_button.isEnabled()
    dialog.begin_add()
    dialog.name_edit.setText('中文範本')
    dialog.template_edit.setText('{title}')
    dialog.save()
    assert runner.calls[-1][0].operation is Operation.SAVE
    assert controller.template_text == '{artist} - {title}'
    candidate = runner.calls[-1][0].candidate
    runner.deliver(loaded(tmp_path/'catalog.json', replace(candidate, revision=1)), outcome=Outcome.COMMITTED)
    assert any(entry.display_name == '中文範本' for entry in controller.catalog_configuration.library.templates)
    assert not window.naming_host.dirty
    dialog.reject()
    assert window.scan_button.isEnabled()


@pytest.mark.parametrize("invalid_tab", [None, 0, 1, 2])
def test_slice1_single_save_validates_all_tabs(qtbot, tmp_path, monkeypatch, invalid_tab):
    monkeypatch.setattr(CatalogManagerDialog, "_question", lambda *args: True)
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog = window.manager_dialog
    assert dialog.apply_button.isHidden() and dialog.reload_button.isHidden()
    assert dialog.reset_button.isHidden() and dialog.delivery_button.isHidden()
    dialog.details_button.click()
    assert not dialog.reload_button.isHidden()
    dialog.details_button.click()
    assert dialog.reload_button.isHidden()

    dialog.begin_add()
    dialog.name_edit.setText("新範本")
    dialog.template_edit.setText("{invalid}" if invalid_tab == 0 else "{title}")
    dialog.tabs.setCurrentIndex(1)
    dialog.alias_editor.add_rule()
    dialog.alias_editor.table.item(0, 0).setText("舊藝人")
    dialog.alias_editor.table.item(0, 1).setText("" if invalid_tab == 1 else "新藝人")
    dialog.tabs.setCurrentIndex(2)
    dialog.cleanup_editor.add_rule()
    dialog.cleanup_editor.table.item(0, 1).setText("" if invalid_tab == 2 else "開頭")
    dialog.tabs.setCurrentIndex(0)
    assert dialog.name_edit.text() == "新範本"
    assert len(runner.calls) == 1
    before = controller.catalog_configuration
    dialog.save_button.click()
    if invalid_tab is not None:
        assert len(runner.calls) == 1 and not window.naming_host.dirty
        assert dialog.form_dirty and controller.catalog_configuration is before
        assert dialog.name_edit.text() == "新範本"
        assert dialog.alias_editor.table.item(0, 0).text() == "舊藝人"
        dialog.reject()
        return

    assert len(runner.calls) == 2
    request = runner.calls[-1][0]
    assert request.operation is Operation.SAVE
    assert request.candidate.templates[0].display_name == "新範本"
    assert request.candidate.artist_aliases == (ArtistAliasRule("舊藝人", "新藝人"),)
    assert request.candidate.title_cleanup_rules == (
        TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "開頭"),)
    dialog.tabs.setCurrentIndex(1)
    dialog.save()
    assert len(runner.calls) == 2 and controller.catalog_configuration is before
    runner.deliver(code="permission_denied", outcome=Outcome.NOT_COMMITTED)
    assert dialog.status_label.text() == "保存失敗，修改仍保留。"
    assert window.naming_host.dirty and dialog.name_edit.text() == "新範本"
    assert dialog.alias_editor.rules == request.candidate.artist_aliases
    assert dialog.cleanup_editor.rules == request.candidate.title_cleanup_rules
    dialog.save_button.click()
    assert len(runner.calls) == 3 and controller.catalog_configuration is before
    committed = loaded(request.path, replace(request.candidate, revision=1))
    runner.deliver(committed, outcome=Outcome.COMMITTED)
    assert controller.catalog_configuration is committed
    assert dialog.status_label.text() == "已保存並套用。"
    dialog.reject()


def test_slice1_delivery_recovery_does_not_dispatch_save(qtbot, tmp_path, monkeypatch):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog, host = window.manager_dialog, window.naming_host
    dialog.begin_add()
    dialog.name_edit.setText("新範本")
    dialog.template_edit.setText("{title}")
    original = host.session.accept_result
    with monkeypatch.context() as patch:
        def fail(result):
            raise RuntimeError("delivery failure")
        patch.setattr(host.session, "accept_result", fail)
        dialog.save_button.click()
        request = runner.calls[-1][0]
        result = runner.deliver(loaded(request.path, replace(request.candidate, revision=1)),
                                outcome=Outcome.COMMITTED)
    assert host.session.accept_result == original
    assert host.undelivered_result is result and host.session.state.pending is request
    assert not dialog.delivery_button.isHidden() and dialog.reload_button.isHidden()
    assert dialog.status_label.text().startswith("無法確認結果")
    dialog.delivery_button.click()
    assert len(runner.calls) == 2 and host.undelivered_result is None
    assert controller.catalog_configuration is result.observation
    assert dialog.delivery_button.isHidden() and dialog.status_label.text() == "已保存並套用。"
    dialog.reject()


@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('accept', [False, True])
def test_explicit_import_is_one_source_and_never_changes_extraction(qtbot, tmp_path, monkeypatch, legacy, accept):
    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog = window.manager_dialog
    source = tmp_path / 'old.json'
    if legacy:
        ApplicationSettingsStore(source).save(ApplicationSettings(
            artist_aliases=(ArtistAliasRule('A', 'B'),), extraction_rules=ExtractionRuleConfig(False, True)))
    else:
        NamingLibraryStore(source).initialize(NamingLibrary(
            templates=(TemplateDefinition('custom.shared', 'Shared', '{title}'),),
            artist_aliases=(ArtistAliasRule('A', 'B'),)))
    observation = NamingImportReader(source).load()
    original = source.read_bytes()
    before = controller.extraction_rules

    def review(preview):
        if accept:
            preview.template_selector.setCurrentIndex(preview.template_selector.count() - 1)
            preview.confirm_button.click()
        else:
            preview.cancel_button.click()
        return preview.result()

    monkeypatch.setattr(NamingImportPreviewDialog, 'exec', review)
    import_runner = Runner()
    dialog.begin_import(source, runner=import_runner)
    import_runner.deliver(observation)
    qtbot.waitUntil(lambda: not window.naming_host.importing)
    if accept:
        assert runner.calls[-1][0].operation is Operation.INITIALIZE
        runner.execute()
        assert controller.artist_alias_rules == (ArtistAliasRule('A', 'B'),)
        assert window.naming_host.active.library.default_template_id == observation.library.available_templates[-1].id
    else:
        assert len(runner.calls) == 1 and not (tmp_path/'catalog.json').exists()
    assert controller.extraction_rules == before and source.read_bytes() == original


def test_invalid_import_and_picker_cancel_no_writes(qtbot, tmp_path, monkeypatch):
    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog = window.manager_dialog
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: ('', ''))
    dialog._import()
    assert not window.naming_host.importing and len(runner.calls) == 1
    bad = tmp_path/'bad.json'; bad.write_text('{bad', encoding='utf8')
    with pytest.raises(NamingLibraryStoreError, match='invalid_document'):
        NamingImportReader(bad).load()
    imported = Runner()
    dialog.begin_import(bad, runner=imported)
    imported.deliver(code='invalid_document')
    qtbot.waitUntil(lambda: not window.naming_host.importing)
    assert len(runner.calls) == 1 and not controller.naming_ready
    assert bad.read_text(encoding='utf8') == '{bad'
    assert not (tmp_path/'catalog.json').exists()


def test_help_hover_and_keyboard_activation(qtbot, tmp_path):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    editor = window.format_editor
    assert editor.help_label.isHidden()
    assert editor.help_button.toolTip() == editor.help_label.text()
    assert 'Optional' in editor.help_button.toolTip() and '.opus / .m4a' in editor.help_button.toolTip()
    assert editor.help_button.accessibleName() == '檔名格式說明'
    editor.help_button.setFocus()
    from PySide6.QtCore import Qt
    qtbot.keyClick(editor.help_button, Qt.Key.Key_Space)
    assert controller.template_text == '{artist} - {title}'


def test_real_background_startup_single_source_no_binding(qtbot, tmp_path, monkeypatch):
    from music_renamer_gui.settings import default_settings_path
    original_extraction = ExtractionRuleConfig(True, True)
    ApplicationSettingsStore().save(ApplicationSettings(
        artist_aliases=(ArtistAliasRule('legacy', 'unused'),), extraction_rules=original_extraction))
    old_bytes = default_settings_path().read_bytes()
    retired_binding = default_settings_path().with_name("naming-binding.json")
    retired_binding.write_bytes(b"retired binding must not be read or rewritten")
    path = default_catalog_path()
    NamingLibraryStore(path).initialize(NamingLibrary(artist_aliases=(ArtistAliasRule('catalog', 'used'),)))
    before = path.read_bytes()
    controller = ApplicationController(extraction_rules=original_extraction, naming_readiness=NamingReadiness.PENDING)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.start_naming_startup()
    qtbot.waitUntil(lambda: controller.naming_ready)
    assert controller.artist_alias_rules == (ArtistAliasRule('catalog', 'used'),)
    assert controller.extraction_rules == original_extraction
    assert controller.active_plan is None and controller.selected_folder is None
    assert path.read_bytes() == before and default_settings_path().read_bytes() == old_bytes
    assert retired_binding.read_bytes() == b"retired binding must not be read or rewritten"
    assert window.close()


def test_save_close_cancel_keeps_true_committed_result(qtbot, tmp_path):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    window.show()
    window._manager_requested()
    host = window.naming_host
    host.update_rules(artist_aliases=(ArtistAliasRule('A', 'B'),), title_cleanup_rules=())
    host.save()
    assert not window.close()
    assert runner.calls[-1][1].is_set()
    candidate = runner.calls[-1][0].candidate
    runner.deliver(loaded(tmp_path/'catalog.json', replace(candidate, revision=1)), outcome=Outcome.COMMITTED)
    assert host.last_result.outcome is Outcome.COMMITTED
    assert controller.artist_alias_rules == (ArtistAliasRule('A', 'B'),)
    assert window.close()


def test_import_cancel_during_read_never_initializes(qtbot, tmp_path, monkeypatch):
    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog = window.manager_dialog
    imported = Runner()
    path = tmp_path/'source.json'
    dialog.begin_import(path, runner=imported)
    dialog.reject()
    assert imported.calls[-1][1].is_set()
    assert window.manager_dialog is dialog
    # Even a late successful read may not revive a cancelled import intent.
    monkeypatch.setattr(NamingImportPreviewDialog, 'exec', lambda *args: pytest.fail('cancelled import prompted'))
    imported.deliver(loaded(path))
    qtbot.waitUntil(lambda: not window.naming_host.importing)
    assert len(runner.calls) == 1 and not controller.naming_ready
    dialog.reject()
    assert window.manager_dialog is None


def test_invalid_catalog_fails_closed_without_replacement(qtbot, tmp_path):
    path = tmp_path/'bad-catalog.json'
    path.write_text('{broken', encoding='utf8')
    controller = ApplicationController(naming_readiness=NamingReadiness.PENDING)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.start_naming_startup(catalog_path=path)
    qtbot.waitUntil(lambda: controller.naming_readiness is NamingReadiness.BLOCKED)
    assert not controller.naming_ready and controller.catalog_configuration is None
    assert path.read_text(encoding='utf8') == '{broken'
    window._manager_requested()
    dialog = window.manager_dialog
    assert all(not button.isVisible() for button in dialog.setup_buttons)
    assert 'invalid_document' in dialog.status_label.toolTip()
    dialog.reject()


def test_selection_only_committed_then_persisted_and_working_text_is_temporary(qtbot, tmp_path, monkeypatch):
    library = NamingLibrary(templates=(TemplateDefinition('custom.one', 'One', '{title}'),))
    window, controller, runner = setup(qtbot, tmp_path, library)
    host = window.naming_host
    controller.set_template_text('{album}')
    window.render_state()
    index = window.template_selector.findData('custom.one')
    monkeypatch.setattr(window, '_confirm_discard_working_text', lambda: False)
    window._template_selection_requested(index)
    assert len(runner.calls) == 1 and controller.template_text == '{album}'
    monkeypatch.setattr(window, '_confirm_discard_working_text', lambda: True)
    window._template_selection_requested(index)
    assert controller.template_text == '{album}'
    candidate = runner.calls[-1][0].candidate
    runner.deliver(loaded(tmp_path/'catalog.json', replace(candidate, revision=1)), outcome=Outcome.COMMITTED)
    assert controller.template_text == '{title}'
    assert host.active.library.default_template_id == 'custom.one'


@pytest.mark.parametrize('change', ['revision', 'readiness', 'media', 'owner'])
def test_selector_confirmation_rejects_obsolete_intent(qtbot, tmp_path, monkeypatch, change):
    library = NamingLibrary(templates=(TemplateDefinition('custom.one', 'One', '{title}'),))
    window, controller, runner = setup(qtbot, tmp_path, library)
    host = window.naming_host
    path = tmp_path / 'catalog.json'
    NamingLibraryStore(path).initialize(library)
    original_bytes = path.read_bytes()
    original_configuration = controller.catalog_configuration
    original_state = host.session.state
    controller.set_template_text('{album}')
    window.render_state()
    confirmations = []

    def confirm():
        confirmations.append(change)
        if change == 'revision':
            controller.set_template_text('new {title}')
        elif change == 'readiness':
            controller.set_naming_readiness(NamingReadiness.BLOCKED, error='source changed')
        elif change == 'media':
            controller.set_busy_task(BusyTask.SCANNING)
        else:
            window.naming_host = None
        return True

    monkeypatch.setattr(window, '_confirm_discard_working_text', confirm)
    index = window.template_selector.findData('custom.one')
    try:
        window._template_selection_requested(index)
        assert confirmations == [change]
        assert controller.template_text == ('new {title}' if change == 'revision' else '{album}')
        assert controller.catalog_configuration is original_configuration
        assert host.session.state is original_state
        assert [request.operation for request, _, _ in runner.calls] == [Operation.LOAD]
        assert host.last_result.outcome is Outcome.READ_ONLY
        assert '已確認保存' not in window.naming_status_label.text()
        assert path.read_bytes() == original_bytes
    finally:
        window.naming_host = host
        controller.set_busy_task(BusyTask.NONE)


def test_failed_selector_close_surfaces_retained_draft(qtbot, tmp_path):
    library = NamingLibrary(templates=(TemplateDefinition('custom.one', 'One', '{title}'),))
    window, controller, runner = setup(qtbot, tmp_path, library)
    window.show()
    window._template_selection_requested(window.template_selector.findData('custom.one'))
    runner.deliver(code='permission_denied', outcome=Outcome.NOT_COMMITTED)
    assert not window.close()
    assert window.manager_dialog is not None and window.naming_host.dirty
    window.manager_dialog._ask = lambda reason: True
    window.manager_dialog.reject()
    assert not window.naming_host.dirty
    assert window.close()


def test_missing_id_invalid_rules_and_parallel_import_rejected(qtbot, tmp_path):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    host = window.naming_host
    before = host.session.state
    with pytest.raises(ValueError):
        host.select_default('custom.missing')
    with pytest.raises(ValueError):
        host.update_rules(artist_aliases=(ArtistAliasRule('', 'B'),), title_cleanup_rules=())
    assert host.session.state is before and len(runner.calls) == 1
    host.reload()
    runner.deliver(MissingNamingLibrary(tmp_path/'catalog.json'))
    window._manager_requested()
    dialog = window.manager_dialog
    imported = Runner()
    dialog.begin_import(tmp_path/'source.json', runner=imported)
    with pytest.raises(NamingSessionError):
        dialog.begin_import(tmp_path/'other.json', runner=Runner())
    dialog.reject()
    imported.deliver(code='cancelled_read')
    qtbot.waitUntil(lambda: not host.importing)
    assert len(runner.calls) == 2 and not controller.naming_ready
    dialog.reject()


@pytest.fixture(autouse=True)
def p2_noninteractive_close(request, monkeypatch):
    if request.node.name.startswith('test_p2_'):
        # A failing assertion must not leave a modal teardown prompt blocking
        # the Red run. No test implicitly approves an import/initialization.
        monkeypatch.setattr(CatalogManagerDialog, '_question', lambda *args: True)
        monkeypatch.setattr(MainWindow, '_confirm_unresolved_exit', lambda *args: True)


def test_p2_success_does_not_mask_next_pending_or_dirty(qtbot, tmp_path):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog, host = window.manager_dialog, window.naming_host
    host.update_rules(artist_aliases=(ArtistAliasRule('A', 'B'),), title_cleanup_rules=())
    host.save()
    first = loaded(tmp_path/'catalog.json', replace(runner.calls[-1][0].candidate, revision=1))
    runner.deliver(first, outcome=Outcome.COMMITTED)
    assert dialog.status_label.text() == '已保存並套用。'
    host.update_rules(artist_aliases=(ArtistAliasRule('A', 'C'),), title_cleanup_rules=())
    assert '未保存' in dialog.status_label.text()
    host.save()
    assert host.session.state.pending is not None
    assert dialog.status_label.text() == '正在保存。'
    assert controller.catalog_configuration == first
    second = loaded(tmp_path/'catalog.json', replace(runner.calls[-1][0].candidate, revision=2), digest='b')
    runner.deliver(second, outcome=Outcome.COMMITTED)
    assert dialog.status_label.text() == '已保存並套用。'
    assert controller.catalog_configuration == second
    dialog.begin_add()
    dialog.name_edit.setText('尚未保存')
    dialog.template_edit.setText('{title}')
    assert dialog.form_dirty and '未保存' in dialog.status_label.text()
    dialog._ask = lambda reason: True
    dialog.reject()


@pytest.mark.parametrize('code,outcome', [('commit_outcome_unknown', Outcome.UNKNOWN),
                                        ('permission_denied', Outcome.NOT_COMMITTED)])
def test_p2_initialize_diagnostics_not_masked_by_missing(qtbot, tmp_path, code, outcome):
    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog, host = window.manager_dialog, window.naming_host
    host.initialize(NamingLibrary())
    assert dialog.status_label.text() == '正在處理命名設定。'
    runner.deliver(code=code, outcome=outcome)
    assert code in dialog.status_label.toolTip()
    assert '尚未建立命名設定' not in dialog.status_label.text()
    assert not controller.naming_ready
    dialog._ask = lambda reason: True
    dialog.reject()
    window._confirm_unresolved_exit = lambda: True


@pytest.mark.parametrize('code,outcome', [('stale_save', Outcome.NOT_COMMITTED),
                                        ('commit_outcome_unknown', Outcome.UNKNOWN)])
def test_p2_reconciliation_stays_visible_after_readback(qtbot, tmp_path, code, outcome):
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog, host = window.manager_dialog, window.naming_host
    host.update_rules(artist_aliases=(ArtistAliasRule('A', 'B'),), title_cleanup_rules=())
    host.save()
    runner.deliver(code=code, outcome=outcome)
    assert code in dialog.status_label.toolTip()
    assert not dialog.reload_button.isHidden() and dialog.reset_button.isHidden()
    dialog._ask = lambda reason: True
    dialog.reload_button.click()
    assert dialog.status_label.text() == '正在處理命名設定。'
    runner.deliver(loaded(tmp_path/'catalog.json', replace(NamingLibrary(), revision=1), digest='b'))
    assert host.session.state.reconciliations and '核對' in dialog.status_label.text()
    assert not controller.naming_ready
    assert not dialog.reset_button.isHidden()
    calls = len(runner.calls)
    dialog.reset_button.click()
    assert len(runner.calls) == calls and controller.naming_ready
    assert not host.session.state.reconciliations
    dialog._ask = lambda reason: True
    dialog.reject()
    window._confirm_unresolved_exit = lambda: True


def test_slice1_unknown_initialize_missing_readback_status(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(CatalogManagerDialog, "_question", lambda *args: True)
    monkeypatch.setattr(MainWindow, "_confirm_unresolved_exit", lambda *args: True)
    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog, host = window.manager_dialog, window.naming_host
    host.initialize(NamingLibrary())
    unknown = runner.deliver(outcome=Outcome.UNKNOWN, code="commit_outcome_unknown")
    assert "請先讀取" in dialog.status_label.text()
    assert dialog.reset_button.isHidden()

    dialog.reload_button.click()
    runner.deliver(code="permission_denied")
    assert "無法確認目前已保存的設定" in dialog.status_label.text()
    assert dialog.reset_button.isHidden()
    assert "permission_denied" in dialog.status_label.toolTip()

    dialog.reload_button.click()
    missing = MissingNamingLibrary(unknown.request.path)
    runner.deliver(missing)
    assert "已完成檢查，目前沒有可採用" in dialog.status_label.text()
    assert "無法直接重新建立" in dialog.status_label.text()
    assert "請先讀取" not in dialog.status_label.text()
    assert dialog.reset_button.isHidden() and not dialog.reset_button.isEnabled()
    assert not dialog.reload_button.isHidden() and dialog.reload_button.isEnabled()
    assert not dialog.save_button.isEnabled()
    assert all(not button.isEnabled() for button in dialog.setup_buttons)
    dialog.setup_buttons[0].click()
    assert [request.operation for request, _, _ in runner.calls] == [
        Operation.LOAD, Operation.INITIALIZE, Operation.LOAD, Operation.LOAD]
    requirement, = host.session.state.reconciliations
    assert requirement.result is unknown and requirement.observed == missing
    assert not controller.naming_ready and controller.catalog_configuration is None
    dialog.details_button.click()
    assert "INITIALIZE: UNKNOWN (commit_outcome_unknown)" in dialog.diagnostics_label.text()
    assert "MissingNamingLibrary" in dialog.diagnostics_label.text()
    dialog.reject()
    assert not dialog.isVisible()


class ImportSubmissionRunner(Runner):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode

    def submit(self, request, cancel, callback):
        super().submit(request, cancel, callback)
        if self.mode == 'rejected':
            from music_renamer_gui.naming_session import SubmissionRejected
            raise SubmissionRejected('submission_failed')
        raise RuntimeError('Store dispatch acceptance is unknown')


def import_through_picker(window, monkeypatch, tmp_path, mode):
    import music_renamer_gui.catalog as catalog
    runner = ImportSubmissionRunner(mode)
    monkeypatch.setattr(catalog, 'ThreadPoolStoreRunner', lambda **kwargs: runner)
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: (str(tmp_path/'source.json'), ''))
    window._manager_requested()
    dialog = window.manager_dialog
    dialog._import()
    return dialog, runner


def test_p2_import_definite_rejection_releases_ownership(qtbot, tmp_path, monkeypatch):
    window, controller, runner = setup(qtbot, tmp_path)
    dialog, imported = import_through_picker(window, monkeypatch, tmp_path, 'rejected')
    qtbot.waitUntil(lambda: not window.naming_host.importing)
    reader = window.naming_host.import_reader
    assert reader.session.state.pending is None
    assert reader.last_result.outcome is Outcome.READ_ONLY
    assert reader.last_result.failure.code == 'submission_failed'
    assert 'submission_failed' in dialog.status_label.toolTip()
    assert len(imported.calls) == 1 and len(runner.calls) == 1
    assert not (tmp_path/'catalog.json').exists()
    dialog.reject()
    assert window.manager_dialog is None


@pytest.mark.parametrize('late_success', [False, True])
def test_p2_import_unknown_close_waits_for_terminal(qtbot, tmp_path, monkeypatch, late_success):
    window, controller, runner = setup(qtbot, tmp_path)
    dialog, imported = import_through_picker(window, monkeypatch, tmp_path, 'unknown')
    host, reader = window.naming_host, window.naming_host.import_reader
    assert host.importing and reader.session.state.pending is not None
    assert imported.calls[-1][1].is_set()
    dialog.reject()
    assert window.manager_dialog is dialog and host.importing
    monkeypatch.setattr(NamingImportPreviewDialog, 'exec', lambda *args: pytest.fail('cancelled dispatch may not initialize'))
    if late_success:
        imported.deliver(loaded(tmp_path/'source.json'))
    else:
        imported.deliver(code='cancelled_read')
    qtbot.waitUntil(lambda: not host.importing)
    assert reader.session.state.pending is None
    assert len(imported.calls) == 1 and len(runner.calls) == 1
    assert not (tmp_path/'catalog.json').exists()
    assert '已取消' in dialog.status_label.text()
    dialog.reject()
    assert window.manager_dialog is None


@pytest.mark.parametrize('destroy_when', ['before_terminal', 'after_terminal'])
def test_p2_import_late_result_after_destroyed_dialog(qtbot, tmp_path, monkeypatch, destroy_when):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    window, controller, runner = setup(qtbot, tmp_path)
    dialog, imported = import_through_picker(window, monkeypatch, tmp_path, 'unknown')
    host, reader = window.naming_host, window.naming_host.import_reader
    monkeypatch.setattr(NamingImportPreviewDialog, 'exec', lambda *args: pytest.fail('destroyed dialog prompted'))
    if destroy_when == 'after_terminal':
        imported.deliver(loaded(tmp_path/'source.json'))
    dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(dialog)
    assert window.manager_dialog is None
    if destroy_when == 'before_terminal':
        imported.deliver(loaded(tmp_path/'source.json'))
    qtbot.waitUntil(lambda: not host.importing)
    assert reader.session.state.pending is None
    assert len(imported.calls) == 1 and len(runner.calls) == 1
    assert not (tmp_path/'catalog.json').exists()
    assert window._manager_available()


def test_p2_import_late_result_after_destroyed_window(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    window, controller, runner = setup(qtbot, tmp_path)
    dialog, imported = import_through_picker(window, monkeypatch, tmp_path, 'unknown')
    host, reader = window.naming_host, window.naming_host.import_reader
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(window) and not isValid(dialog)
    imported.deliver(loaded(tmp_path/'source.json'))
    qtbot.waitUntil(lambda: not host.importing)
    assert reader.session.state.pending is None and len(runner.calls) == 1


@pytest.fixture
def history_manager(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(CatalogManagerDialog, "_question", lambda *args: True)
    monkeypatch.setattr(MainWindow, "_confirm_unresolved_exit", lambda *args: True)
    window, controller, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    yield window.manager_dialog, controller, runner
    if window.manager_dialog is not None:
        window.manager_dialog.reject()


def test_slice2_cross_tab_history_invalid_text_and_no_io(history_manager):
    from dataclasses import fields
    from music_renamer_gui.template_manager import ManagerEditSnapshot
    dialog, controller, runner = history_manager
    initial = dialog.capture_edit_snapshot()
    config, revision = controller.catalog_configuration, controller.input_revision
    dialog.begin_add()
    dialog.name_edit.setText("甲")
    dialog.name_edit.setText("甲乙")
    dialog.name_edit.setText("甲乙丙")
    assert len(dialog._history) == 3  # Baseline, begin-add, one name input.
    dialog.template_edit.setText("{bad")
    dialog.tabs.setCurrentIndex(1)
    before = len(dialog._history)
    dialog.alias_editor.add_rule()
    assert len(dialog._history) == before + 1
    assert dialog.alias_editor.rules == (ArtistAliasRule("", ""),)
    dialog.tabs.setCurrentIndex(2)
    dialog.cleanup_editor.add_rule()
    final = dialog.capture_edit_snapshot()
    dialog.undo_edit()
    assert dialog.cleanup_editor.rules == () and dialog.alias_editor.rules == final.aliases
    dialog.undo_edit()
    assert dialog.alias_editor.rules == () and dialog.template_edit.text() == "{bad"
    dialog.undo_edit()
    assert dialog.template_edit.text() == "" and dialog.name_edit.text() == "甲乙丙"
    dialog.undo_edit()
    assert dialog.name_edit.text() == "" and dialog._adding
    dialog.undo_edit()
    assert dialog.capture_edit_snapshot() == initial
    assert not dialog.form_dirty and not dialog.host.dirty
    for _ in range(5):
        dialog.redo_edit()
    assert dialog.capture_edit_snapshot() == final
    assert len(runner.calls) == 1 and controller.catalog_configuration is config
    assert controller.input_revision == revision
    assert {field.name for field in fields(ManagerEditSnapshot)} == {
        "library", "selected_id", "adding", "selection_missing", "replacement_id",
        "name", "template", "aliases", "cleanup", "working_templates"}


def test_slice2_history_limit_dedup_and_branch(history_manager):
    dialog, _, runner = history_manager
    dialog.begin_add()
    dialog.name_edit.setText("New")
    for i in range(65):
        dialog._history_merge_key = None
        dialog.template_edit.setText(str(i))
    assert len(dialog._history) == 50 and dialog._history_index == 49
    dialog._record_edit_snapshot()
    assert len(dialog._history) == 50
    dialog.undo_edit()
    assert dialog.redo_button.isEnabled()
    dialog.name_edit.setText("Branch")
    assert not dialog.redo_button.isEnabled()
    assert len(runner.calls) == 1


def test_slice2_template_copy_delete_stable_ids(history_manager):
    dialog, _, runner = history_manager
    original = dialog.capture_edit_snapshot()
    dialog.copy_selected()
    copied = dialog._selected_id
    assert copied.startswith("custom.")
    dialog.delete_selected()
    assert copied not in [item.id for item in dialog.host.library.templates]
    dialog.undo_edit()
    assert dialog._selected_id == copied
    assert copied in [item.id for item in dialog._template_working]
    assert dialog.host.library.templates == ()
    dialog.undo_edit()
    assert dialog.capture_edit_snapshot() == original
    dialog.redo_edit()
    assert dialog._selected_id == copied
    dialog.redo_edit()
    assert dialog.host.library.templates == ()
    assert len(runner.calls) == 1


def test_slice2_delete_default_and_replacement_restored(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(CatalogManagerDialog, "_question", lambda *args: True)
    library = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "{title}"),),
                            default_template_id="custom.one")
    window, controller, runner = setup(qtbot, tmp_path, library)
    window._manager_requested()
    dialog = window.manager_dialog
    dialog._show_entry("custom.one")
    dialog.refresh()
    dialog.replacement_combo.setCurrentIndex(dialog.replacement_combo.findData("builtin.music-renamer"))
    dialog.delete_selected()
    assert dialog.host.library.default_template_id == "builtin.music-renamer"
    dialog.undo_edit()
    assert dialog.host.library.default_template_id == "custom.one"
    assert dialog.host.library.resolve_template("custom.one").display_name == "One"
    assert dialog.replacement_combo.currentData() == "builtin.music-renamer"
    assert controller.catalog_configuration.library == library and len(runner.calls) == 1
    dialog.reject()


def test_slice2_rules_edit_and_order(history_manager):
    dialog, _, runner = history_manager
    dialog.tabs.setCurrentIndex(1)
    dialog.alias_editor.add_rule()
    dialog.alias_editor.table.item(0, 0).setText("A")
    dialog.alias_editor.table.item(0, 1).setText("B")
    alias_state = dialog.capture_edit_snapshot()
    dialog.tabs.setCurrentIndex(2)
    for value in ("Prefix", "Suffix"):
        dialog.cleanup_editor.add_rule()
        row = dialog.cleanup_editor.table.rowCount() - 1
        dialog.cleanup_editor.table.item(row, 1).setText(value)
    ordered = dialog.cleanup_editor.rules
    dialog.cleanup_editor.table.selectRow(1)
    dialog.cleanup_editor.move_selected_up()
    assert dialog.cleanup_editor.rules == ordered[::-1]
    dialog.undo_edit()
    assert dialog.cleanup_editor.rules == ordered
    dialog.redo_edit()
    assert dialog.cleanup_editor.rules == ordered[::-1]
    while dialog._history_index > 0 and dialog.cleanup_editor.rules:
        dialog.undo_edit()
    assert dialog.alias_editor.rules == alias_state.aliases
    assert len(runner.calls) == 1


def test_slice2_failed_add_then_success_resets_history(history_manager, tmp_path):
    dialog, controller, runner = history_manager
    dialog.begin_add()
    dialog.name_edit.setText("Saved")
    dialog.template_edit.setText("{title}")
    dialog.save_button.click()
    request = runner.calls[-1][0]
    copied_id = dialog._selected_id
    assert not dialog._adding and copied_id.startswith("custom.")
    assert not dialog.undo_button.isEnabled()
    saved_index = dialog._history_index
    dialog.undo_edit()
    assert dialog._history_index == saved_index
    runner.deliver(outcome=Outcome.NOT_COMMITTED, code="permission_denied")
    assert dialog.undo_button.isEnabled() and dialog._history_index == saved_index
    normalized = dialog.capture_edit_snapshot()
    dialog.undo_edit()
    dialog.redo_edit()
    assert dialog.capture_edit_snapshot() == normalized
    assert dialog._selected_id == copied_id and not dialog._adding
    assert [item.id for item in dialog.host.library.templates] == [copied_id]
    dialog.save_button.click()
    request = runner.calls[-1][0]
    committed = loaded(request.path, replace(request.candidate, revision=1))
    runner.deliver(committed, outcome=Outcome.COMMITTED)
    assert controller.catalog_configuration is committed
    assert len(dialog._history) == 1 and dialog._history_index == 0
    assert not dialog.undo_button.isEnabled() and not dialog.redo_button.isEnabled()


@pytest.mark.parametrize("code,outcome", [
    ("stale_save", Outcome.NOT_COMMITTED), ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_slice2_unknown_readback_adopt_history(history_manager, code, outcome):
    dialog, controller, runner = history_manager
    dialog.copy_selected()
    dialog.save_button.click()
    runner.deliver(code=code, outcome=outcome)
    history = tuple(dialog._history)
    index = dialog._history_index
    assert not dialog.undo_button.isEnabled()
    dialog.undo_edit()
    assert tuple(dialog._history) == history and dialog._history_index == index
    dialog.reload_button.click()
    readback = loaded(runner.calls[-1][0].path, replace(NamingLibrary(), revision=1))
    runner.deliver(readback)
    assert tuple(dialog._history) == history and not dialog.undo_button.isEnabled()
    count = len(runner.calls)
    dialog.reset_button.click()
    assert controller.catalog_configuration is readback
    assert len(runner.calls) == count and len(dialog._history) == 1


def test_slice2_native_text_focus_and_shortcuts(history_manager, qtbot, monkeypatch):
    from PySide6.QtCore import Qt
    dialog, _, runner = history_manager
    dialog.begin_add()
    dialog.name_edit.setFocus()
    qtbot.keyClicks(dialog.name_edit, "Name")
    assert not dialog.undo_shortcut.isEnabled()
    # Native text undo must never invoke the dialog's restore path.
    restores = []
    original = dialog.restore_edit_snapshot
    def tracked_restore(snapshot):
        restores.append(snapshot)
        return original(snapshot)
    monkeypatch.setattr(dialog, "restore_edit_snapshot", tracked_restore)
    qtbot.keyClick(dialog.name_edit, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert dialog._adding and dialog.name_edit.text() == ""
    qtbot.keyClick(dialog.name_edit, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert dialog._adding and restores == []
    qtbot.keyClick(dialog.name_edit, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert dialog._adding and restores == []
    dialog.template_edit.setFocus()
    assert dialog._history_merge_key is None
    dialog.template_edit.setText("{title}")
    dialog.tabs.setCurrentIndex(1)
    dialog.alias_editor.add_rule()
    table = dialog.alias_editor.table
    table.setCurrentCell(0, 0)
    table.editItem(table.item(0, 0))
    qtbot.waitUntil(lambda: isinstance(QApplication.focusWidget(), QLineEdit))
    assert not dialog.undo_shortcut.isEnabled()
    editor = QApplication.focusWidget()
    qtbot.keyClicks(editor, "Artist")
    qtbot.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClick(editor, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert restores == []
    dialog.save_button.setFocus()
    qtbot.waitUntil(lambda: dialog.undo_shortcut.isEnabled())
    # A shortcut outside text editing invokes exactly one dialog restoration.
    qtbot.keyClick(dialog.save_button, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert len(restores) == 1
    qtbot.keyClick(dialog.save_button, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert len(restores) == 2
    assert len(runner.calls) == 1


def test_slice2_restore_builtin_protection(history_manager):
    dialog, _, _ = history_manager
    original = dialog.capture_edit_snapshot()
    with pytest.raises(NamingSessionError, match="protected_template"):
        dialog.restore_edit_snapshot(replace(original, name="Change builtin"))
    assert dialog.capture_edit_snapshot() == original

def test_slice2_generation_context_and_restore_guards(history_manager, monkeypatch):
    dialog, controller, runner = history_manager
    dialog.copy_selected()
    snapshot = dialog._history[0]
    state = dialog.host.session.state
    config, revision = controller.catalog_configuration, controller.input_revision
    generation = dialog._form_generation
    dialog.restore_edit_snapshot(snapshot)
    assert dialog._form_generation > generation
    assert dialog.host.session.state.draft_generation > state.draft_generation
    assert dialog.host.session.state.library_draft.base_token == state.library.token
    assert controller.catalog_configuration is config and controller.input_revision == revision
    assert len(runner.calls) == 1
    for field in ("_confirming", "_close_in_progress"):
        with monkeypatch.context() as patch:
            patch.setattr(dialog, field, True)
            with pytest.raises(NamingSessionError):
                dialog.restore_edit_snapshot(snapshot)
    with monkeypatch.context() as patch:
        patch.setattr(dialog.host, "importing", True)
        with pytest.raises(NamingSessionError):
            dialog.restore_edit_snapshot(snapshot)
    assert len(runner.calls) == 1


def test_slice2_undelivered_save_preserves_history(history_manager, monkeypatch):
    dialog, controller, runner = history_manager
    dialog.copy_selected()
    with monkeypatch.context() as patch:
        def fail(result):
            raise RuntimeError("delivery failure")
        patch.setattr(dialog.host.session, "accept_result", fail)
        dialog.save_button.click()
        request = runner.calls[-1][0]
        before = tuple(dialog._history)
        result = runner.deliver(loaded(request.path, replace(request.candidate, revision=1)),
                                outcome=Outcome.COMMITTED)
    assert tuple(dialog._history) == before and not dialog.undo_button.isEnabled()
    with pytest.raises(NamingSessionError):
        dialog.restore_edit_snapshot(before[0])
    dialog.delivery_button.click()
    assert len(runner.calls) == 2 and controller.catalog_configuration is result.observation
    assert len(dialog._history) == 1 and not dialog.undo_button.isEnabled()


def test_slice2_success_then_another_failed_add_is_normalized(history_manager):
    dialog, _, runner = history_manager
    dialog.copy_selected()
    dialog.save()
    first = runner.calls[-1][0]
    runner.deliver(loaded(first.path, replace(first.candidate, revision=1)), outcome=Outcome.COMMITTED)
    assert len(dialog._history) == 1
    dialog.begin_add()
    dialog.name_edit.setText("Second")
    dialog.template_edit.setText("{title}")
    dialog.save()
    second_id = dialog._selected_id
    runner.deliver(code="permission_denied", outcome=Outcome.NOT_COMMITTED)
    dialog.undo_edit()
    dialog.redo_edit()
    assert not dialog._adding and dialog._selected_id == second_id
    dialog.save()
    assert [item.id for item in runner.calls[-1][0].candidate.templates].count(second_id) == 1
    runner.deliver(code="permission_denied", outcome=Outcome.NOT_COMMITTED)


def test_slice2_navigation_preserves_history_and_undo_to_dirty_open(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(CatalogManagerDialog, "_question", lambda *args: True)
    window, _, runner = setup(qtbot, tmp_path, NamingLibrary())
    window.naming_host.copy("builtin.music-renamer", "Retained")
    window._manager_requested()
    dialog = window.manager_dialog
    opened = dialog.capture_edit_snapshot()
    count = len(dialog._history)
    dialog.tabs.setCurrentIndex(1)
    dialog.tabs.setCurrentIndex(0)
    dialog.list.setCurrentRow(1)
    assert len(dialog._history) == count
    dialog.begin_add()
    dialog.undo_edit()
    assert dialog.host.dirty  # The opening state was already an unsaved draft.
    assert dialog.host.library.templates == opened.library.templates
    assert len(runner.calls) == 1
    dialog.reject()


def test_slice2_clean_readback_preserves_history_until_explicit_adopt(history_manager):
    dialog, controller, runner = history_manager
    dialog.copy_selected()
    dialog.undo_edit()
    assert not dialog.host.dirty and dialog.redo_button.isEnabled()
    history = tuple(dialog._history)
    dialog.details_button.click()
    dialog.reload_button.click()
    readback = loaded(runner.calls[-1][0].path, replace(NamingLibrary(), revision=1), digest="b")
    runner.deliver(readback)
    assert tuple(dialog._history) == history
    assert not dialog.redo_button.isEnabled()
    dialog.reset_button.click()
    assert len(dialog._history) == 1 and controller.catalog_configuration is readback

def test_slice2_late_old_result_does_not_reset_new_history(history_manager):
    dialog, controller, runner = history_manager
    dialog.copy_selected()
    dialog.save()
    first = runner.calls[-1][0]
    committed = loaded(first.path, replace(first.candidate, revision=1))
    old_callback = runner.calls[-1][2]
    result = runner.deliver(committed, outcome=Outcome.COMMITTED)
    dialog.begin_add()
    dialog.name_edit.setText("Still editing")
    dialog.template_edit.setText("{invalid")
    dialog.save()
    before = dialog.capture_edit_snapshot()
    history, index = tuple(dialog._history), dialog._history_index
    feedback = dialog.status_label.text()
    old_callback(result)
    assert dialog.capture_edit_snapshot() == before
    assert tuple(dialog._history) == history and dialog._history_index == index
    assert dialog.status_label.text() == feedback
    assert controller.catalog_configuration is committed and len(runner.calls) == 2


def select_template(dialog, template_id):
    from PySide6.QtCore import Qt
    for row in range(dialog.list.count()):
        item = dialog.list.item(row)
        if item.data(Qt.ItemDataRole.UserRole) == template_id:
            dialog.list.setCurrentItem(item)
            return
    raise AssertionError(f"Missing list item: {template_id}")


def test_slice3_blank_add_visible_selected_focused_and_dirty(history_manager, qtbot, monkeypatch):
    dialog, controller, runner = history_manager
    baseline = dialog.host.session.state
    config, revision = controller.catalog_configuration, controller.input_revision
    count = dialog.list.count()
    dialog.begin_add()
    target = dialog._selected_id
    assert target.startswith("custom.") and dialog.list.count() == count + 1
    assert "未命名範本（未保存）" in dialog.list.currentItem().text()
    assert dialog.name_edit.text() == dialog.template_edit.text() == ""
    qtbot.waitUntil(lambda: dialog.name_edit.hasFocus())
    assert dialog.form_dirty and dialog.save_button.isEnabled()
    assert dialog.host.session.state is baseline and len(runner.calls) == 1
    assert controller.catalog_configuration is config and controller.input_revision == revision
    monkeypatch.setattr(dialog, "_ask", lambda reason: False)
    dialog.reject()
    assert not dialog._close_accepted and dialog._selected_id == target
    monkeypatch.setattr(dialog, "_ask", lambda reason: True)
    dialog.reject()
    assert dialog._close_accepted and dialog._template_working == ()
    assert len(runner.calls) == 1


def test_slice3_invalid_text_survives_template_and_tab_navigation(history_manager, monkeypatch):
    dialog, _, runner = history_manager
    monkeypatch.setattr(dialog, "_ask", lambda reason: pytest.fail("Navigation must not ask to discard"))
    dialog.begin_add()
    first = dialog._selected_id
    dialog.name_edit.setText("  ")
    dialog.template_edit.setText("{bad")
    dialog.begin_add()
    second = dialog._selected_id
    dialog.name_edit.setText("Same")
    dialog.template_edit.setText("{title}")
    count = len(dialog._history)
    select_template(dialog, first)
    assert dialog.name_edit.text() == "  " and dialog.template_edit.text() == "{bad"
    for index in (1, 2, 0):
        dialog.tabs.setCurrentIndex(index)
    select_template(dialog, second)
    assert dialog.name_edit.text() == "Same" and dialog.template_edit.text() == "{title}"
    assert len(dialog._history) == count and len(runner.calls) == 1
    monkeypatch.setattr(dialog, "_ask", lambda reason: True)


def test_slice3_copy_raw_invalid_content_unique_names_and_stable_history(history_manager):
    dialog, controller, runner = history_manager
    config = controller.catalog_configuration
    dialog.begin_add()
    first = dialog._selected_id
    dialog.name_edit.setText("歌曲")
    dialog.template_edit.setText("{invalid")
    dialog.copy_selected()
    second, name = dialog._selected_id, dialog.name_edit.text()
    assert first != second and dialog.template_edit.text() == "{invalid"
    assert name == "歌曲（複本）"
    select_template(dialog, first)
    dialog.copy_selected()
    third = dialog._selected_id
    assert dialog.name_edit.text() == "歌曲（複本 2）"
    copied = dialog.capture_edit_snapshot()
    dialog.undo_edit()
    assert third not in [entry.id for entry in dialog._template_working]
    dialog.redo_edit()
    assert dialog.capture_edit_snapshot() == copied and dialog._selected_id == third
    dialog.delete_selected()
    assert dialog._selected_id == second
    dialog.undo_edit()
    assert dialog.capture_edit_snapshot() == copied
    dialog.redo_edit()
    assert dialog._selected_id == second
    assert dialog.host.library.templates == () and len(runner.calls) == 1
    assert controller.catalog_configuration is config


@pytest.mark.parametrize("name,body,code", [
    ("", "{title}", "invalid_text"),
    ("One", "{title}", "duplicate_template_name"),
    ("Two", "{invalid}", "invalid_template"),
])
def test_slice3_any_invalid_template_is_zero_save_zero_partial_draft(history_manager, name, body, code):
    dialog, controller, runner = history_manager
    config = controller.catalog_configuration
    dialog.begin_add()
    first = dialog._selected_id
    dialog.name_edit.setText("One")
    dialog.template_edit.setText("{title}")
    dialog.begin_add()
    second = dialog._selected_id
    dialog.name_edit.setText(name)
    dialog.template_edit.setText(body)
    dialog.alias_editor.add_rule()
    dialog.alias_editor.table.item(0, 0).setText("A")
    dialog.alias_editor.table.item(0, 1).setText("B")
    before = dialog.host.session.state
    snapshot = dialog.capture_edit_snapshot()
    dialog.save()
    assert dialog.host.session.state is before and len(runner.calls) == 1
    assert dialog.capture_edit_snapshot() == snapshot
    assert code in dialog.status_label.text() and second in dialog.status_label.text()
    assert first in [entry.id for entry in dialog._template_working]
    assert controller.catalog_configuration is config


def test_slice3_multiple_templates_and_rules_one_candidate_one_save(history_manager, monkeypatch):
    dialog, controller, runner = history_manager
    config = controller.catalog_configuration
    ids = []
    for name in ("One", "Two", "Three"):
        dialog.begin_add()
        ids.append(dialog._selected_id)
        dialog.name_edit.setText(name)
        dialog.template_edit.setText("{title}")
    dialog.alias_editor.add_rule()
    dialog.alias_editor.table.item(0, 0).setText("A")
    dialog.alias_editor.table.item(0, 1).setText("B")
    dialog.cleanup_editor.add_rule()
    dialog.cleanup_editor.table.item(0, 1).setText("Prefix")
    applies = []
    apply = dialog.host._apply
    def tracked(candidate):
        applies.append(candidate)
        apply(candidate)
    monkeypatch.setattr(dialog.host, "_apply", tracked)
    dialog.save()
    assert len(applies) == 1 and len(runner.calls) == 2
    request = runner.calls[-1][0]
    assert request.operation is Operation.SAVE
    assert [entry.id for entry in request.candidate.templates] == ids
    assert request.candidate.artist_aliases == (ArtistAliasRule("A", "B"),)
    assert len(request.candidate.title_cleanup_rules) == 1
    assert controller.catalog_configuration is config
    committed = loaded(request.path, replace(request.candidate, revision=1))
    runner.deliver(committed, outcome=Outcome.COMMITTED)
    assert controller.catalog_configuration is committed and not dialog.form_dirty
    assert len(dialog._history) == 1 and dialog._template_working == ()


def test_slice3_name_swap_validated_as_complete_candidate(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(CatalogManagerDialog, "_question", lambda *args: True)
    library = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "{title}"),
                                       TemplateDefinition("custom.two", "Two", "{artist}")))
    window, _, runner = setup(qtbot, tmp_path, library)
    window._manager_requested()
    dialog = window.manager_dialog
    select_template(dialog, "custom.one")
    dialog.name_edit.setText("Two")
    select_template(dialog, "custom.two")
    dialog.name_edit.setText("One")
    dialog.save()
    assert len(runner.calls) == 2
    assert [entry.display_name for entry in runner.calls[-1][0].candidate.templates] == ["Two", "One"]
    runner.deliver(code="permission_denied", outcome=Outcome.NOT_COMMITTED)
    dialog.reject()


def test_slice3_multi_save_failure_undo_redo_retry_preserves_ids(history_manager):
    dialog, controller, runner = history_manager
    config = controller.catalog_configuration
    for name in ("First", "Second"):
        dialog.begin_add()
        dialog.name_edit.setText(name)
        dialog.template_edit.setText("{title}")
    ids = [entry.id for entry in dialog._template_working]
    dialog.save()
    runner.deliver(code="permission_denied", outcome=Outcome.NOT_COMMITTED)
    snapshot = dialog.capture_edit_snapshot()
    assert "[未保存]" in dialog.list.currentItem().text()
    dialog.undo_edit()
    dialog.redo_edit()
    assert dialog.capture_edit_snapshot() == snapshot
    assert controller.catalog_configuration is config
    dialog.save()
    assert [entry.id for entry in runner.calls[-1][0].candidate.templates] == ids
    assert len(runner.calls) == 3
    runner.deliver(code="permission_denied", outcome=Outcome.NOT_COMMITTED)


def test_slice3_default_delete_requires_existing_replacement(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(CatalogManagerDialog, "_question", lambda *args: True)
    library = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "{title}"),),
                            default_template_id="custom.one")
    window, controller, runner = setup(qtbot, tmp_path, library)
    window._manager_requested()
    dialog = window.manager_dialog
    dialog.begin_add()
    new_id = dialog._selected_id
    select_template(dialog, "custom.one")
    assert dialog.replacement_combo.findData(new_id) == -1
    before = dialog.capture_edit_snapshot()
    state = dialog.host.session.state
    dialog.delete_selected()
    assert dialog.host.session.state is state
    assert dialog.capture_edit_snapshot() == before
    dialog.replacement_combo.setCurrentIndex(dialog.replacement_combo.findData("builtin.music-renamer"))
    dialog.delete_selected()
    assert dialog.host.library.default_template_id == "builtin.music-renamer"
    assert dialog._selected_id == new_id
    dialog.undo_edit()
    assert dialog._selected_id == "custom.one" and dialog.host.library.default_template_id == "custom.one"
    assert controller.catalog_configuration.library is library and len(runner.calls) == 1
    dialog.reject()


def test_slice3_builtin_readonly_and_tampered_form_cannot_save(history_manager):
    dialog, controller, runner = history_manager
    before = dialog.host.session.state
    config = controller.catalog_configuration
    assert dialog.name_edit.isReadOnly() and dialog.template_edit.isReadOnly()
    assert not dialog.delete_button.isEnabled()
    dialog.delete_selected()
    dialog.name_edit.setText("Tampered")
    dialog.save()
    assert dialog.host.session.state is before and len(runner.calls) == 1
    assert controller.catalog_configuration is config
    assert "protected_template" in dialog.status_label.text()


def test_slice3_history_limit_multitemplate_roundtrip(history_manager):
    dialog, controller, runner = history_manager
    config, revision = controller.catalog_configuration, controller.input_revision
    for _ in range(65):
        dialog.begin_add()
    final = dialog.capture_edit_snapshot()
    ids = [entry.id for entry in final.working_templates]
    assert len(ids) == len(set(ids)) == 65 and len(dialog._history) == 50
    for _ in range(49):
        dialog.undo_edit()
    assert dialog._history_index == 0 and len(dialog._template_working) == 16
    for _ in range(49):
        dialog.redo_edit()
    assert dialog.capture_edit_snapshot() == final
    assert len(runner.calls) == 1 and controller.catalog_configuration is config
    assert controller.input_revision == revision


def test_slice3_readback_keeps_raw_rows_until_explicit_adopt(history_manager):
    dialog, _, runner = history_manager
    dialog.begin_add()
    target = dialog._selected_id
    dialog.template_edit.setText("{bad")
    edits, history = dialog._template_working, tuple(dialog._history)
    dialog.reload()
    readback = loaded(runner.calls[-1][0].path, replace(NamingLibrary(), revision=1), digest="b")
    runner.deliver(readback)
    assert dialog._template_working == edits and tuple(dialog._history) == history
    assert dialog._selected_id == target and dialog.template_edit.text() == "{bad"
    assert not dialog.undo_button.isEnabled()
    count = len(runner.calls)
    dialog.use_loaded_library()
    assert dialog._template_working == () and not dialog.form_dirty
    assert len(dialog._history) == 1 and len(runner.calls) == count


def test_slice3_late_load_never_overwrites_new_raw_text(history_manager):
    dialog, _, runner = history_manager
    dialog.begin_add()
    target = dialog._selected_id
    dialog.reload()
    old_callback = runner.calls[-1][2]
    result = runner.deliver(loaded(runner.calls[-1][0].path))
    dialog.template_edit.setText("{bad-later")
    before = dialog.capture_edit_snapshot()
    old_callback(result)
    assert dialog.capture_edit_snapshot() == before
    assert dialog._selected_id == target and dialog.template_edit.text() == "{bad-later"


def test_slice3_changed_memory_draft_cannot_silently_rebase_raw_edits(history_manager):
    dialog, controller, runner = history_manager
    config = controller.catalog_configuration
    dialog.begin_add()
    target = dialog._selected_id
    dialog.name_edit.setText("Working")
    dialog.template_edit.setText("{title}")
    # Another controlled Host edit changes the in-memory basis, not its CAS token.
    dialog.host.copy("builtin.music-renamer", "Other", new_id="custom.other")
    state = dialog.host.session.state
    snapshot = dialog.capture_edit_snapshot()
    dialog.save()
    assert dialog.host.session.state is state and len(runner.calls) == 1
    assert dialog.capture_edit_snapshot() == snapshot and dialog._selected_id == target
    assert controller.catalog_configuration is config
    dialog.use_loaded_library()
    assert not dialog.form_dirty and dialog._template_working == ()


@pytest.mark.parametrize("page", ["alias", "cleanup"])
def test_slice3_invalid_rules_do_not_partially_add_valid_templates(history_manager, page):
    dialog, _, runner = history_manager
    dialog.begin_add()
    target = dialog._selected_id
    dialog.name_edit.setText("Valid")
    dialog.template_edit.setText("{title}")
    editor = dialog.alias_editor if page == "alias" else dialog.cleanup_editor
    editor.add_rule()  # empty rule is invalid
    state = dialog.host.session.state
    snapshot = dialog.capture_edit_snapshot()
    dialog.save()
    assert dialog.host.session.state is state and len(runner.calls) == 1
    assert dialog.capture_edit_snapshot() == snapshot
    assert target not in [entry.id for entry in dialog.host.library.templates]


@pytest.fixture
def export_ui(monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    notices = []
    monkeypatch.setattr(QMessageBox, "information",
                        lambda parent, title, message: notices.append(("info", message)))
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda parent, title, message: notices.append(("warning", message)))
    monkeypatch.setattr(CatalogManagerDialog, "_question", lambda *args: True)
    monkeypatch.setattr(MainWindow, "_confirm_unresolved_exit", lambda *args: True)
    return notices


def test_export_saved_catalog_round_trip_through_existing_import(qtbot, tmp_path, monkeypatch, export_ui):
    import json

    source_dir = tmp_path / "source"
    source_dir.mkdir()
    window, controller, runner = setup(qtbot, source_dir)
    host = window.naming_host
    host.initialize(NamingLibrary())
    assert runner.execute().outcome is Outcome.COMMITTED
    custom = host.copy("builtin.music-renamer", "自訂", new_id="custom.portable")
    host.edit(custom, "我的範本", "{title} - {artist}")
    host.update_rules(artist_aliases=(ArtistAliasRule("藝人 A", "藝人 B"),),
                      title_cleanup_rules=(
                          TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "前綴"),
                          TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, "後綴"),
                      ))
    host.save()
    assert runner.execute().outcome is Outcome.COMMITTED
    host.select_default(custom)
    assert runner.execute().outcome is Outcome.COMMITTED
    source_path = source_dir / "catalog.json"
    source = NamingLibraryStore(source_path)
    saved = source.load()
    original = source_path.read_bytes()
    assert saved.token.revision > 0
    controller.set_template_text("{album}")
    window._manager_requested()
    dialog = window.manager_dialog
    host.update_rules(artist_aliases=(ArtistAliasRule("草稿", "沒有保存"),),
                      title_cleanup_rules=saved.library.title_cleanup_rules)
    dialog.name_edit.setText("未保存的範本名稱")
    assert dialog.form_dirty and host.dirty

    def checkpoint():
        return (host.session.state, dialog.form_dirty, host.dirty, tuple(dialog._history),
                dialog._history_index, dialog.undo_button.isEnabled(), dialog.redo_button.isEnabled(),
                len(runner.calls), controller.template_text, controller.extraction_rules)

    before = checkpoint()
    backup_base = tmp_path / "命名 設定 備份"
    backup = backup_base.with_suffix(".json")

    def choose(*args, **kwargs):
        assert args[2:4] == ("music-renamer-naming-settings.json", "JSON files (*.json)")
        assert kwargs["options"] == QFileDialog.Option.DontConfirmOverwrite
        return str(backup_base), "JSON files (*.json)"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    assert dialog.export_button.isEnabled()
    dialog.export_button.click()
    qtbot.waitUntil(lambda: len(export_ui) == 2)
    assert export_ui == [
        ("info", "目前有尚未儲存的修改；匯出檔不會包含這些修改。"),
        ("info", "已匯出已儲存的命名設定。"),
    ]
    assert checkpoint() == before
    assert source_path.read_bytes() == original and source.load() == saved
    exported = NamingLibraryStore(backup).load().library
    assert exported == replace(saved.library, revision=0)
    assert exported.default_template_id == custom
    assert exported.templates[0].id == "custom.portable"
    assert [item.text for item in exported.title_cleanup_rules] == ["前綴", "後綴"]
    data = json.loads(backup.read_bytes())
    assert set(data) == {"schema_version", "revision", "artist_aliases", "title_cleanup_rules",
                         "templates", "default_template_id"}
    assert data["schema_version"] == 1 and data["revision"] == 0
    assert not any(item["id"].startswith("builtin.") for item in data["templates"])
    assert list(tmp_path.glob(".naming-export-*")) == []
    dialog.reject()

    # Existing Library import uses a different destination and an explicit default.
    target_dir = tmp_path / "separate-import"
    target_dir.mkdir()
    target_window, _, target_runner = setup(qtbot, target_dir)
    target_window._manager_requested()
    target_dialog = target_window.manager_dialog
    def confirm(preview):
        assert backup.name in preview.summary.text()
        assert "Library v1" in preview.summary.text()
        assert preview.selected_template_id is None
        preview.template_selector.setCurrentIndex(preview.template_selector.findData(custom))
        preview.confirm_button.click()
        return preview.result()

    monkeypatch.setattr(NamingImportPreviewDialog, "exec", confirm)
    original_backup = backup.read_bytes()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(backup), ""))
    target_dialog.setup_buttons[1].click()
    qtbot.waitUntil(lambda: len(target_runner.calls) == 2 and not target_window.naming_host.importing)
    assert target_runner.calls[-1][0].operation is Operation.INITIALIZE
    assert target_runner.execute().outcome is Outcome.COMMITTED
    assert NamingLibraryStore(target_dir / "catalog.json").load().library == exported
    assert backup.read_bytes() == original_backup
    assert source_path.read_bytes() == original and source.load() == saved


@pytest.mark.parametrize("state", ["missing", "unknown", "stale", "load-error"])
def test_export_rejects_unconfirmed_observations(qtbot, tmp_path, monkeypatch, export_ui, state):
    window, _, runner = setup(qtbot, tmp_path, None if state == "missing" else NamingLibrary())
    host = window.naming_host
    window._manager_requested()
    dialog = window.manager_dialog
    if state in ("unknown", "stale"):
        host.copy("builtin.music-renamer", "草稿", new_id="custom.draft")
        host.save()
        if state == "unknown":
            runner.deliver(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
        else:
            runner.deliver(code="stale_save", outcome=Outcome.NOT_COMMITTED)
    elif state == "load-error":
        host.reload()
        runner.deliver(code="io_error")

    def unexpected(*args, **kwargs):
        pytest.fail("Opened export picker without a confirmed saved snapshot")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", unexpected)
    assert not dialog.export_button.isEnabled()
    dialog._export_naming_settings()
    assert export_ui == [("warning", "目前無法確認已儲存的命名設定，請先建立或重新讀取設定。")]
    assert not list(tmp_path.glob("*.json"))


@pytest.mark.parametrize("action", ["cancel", "close", "reload"])
def test_export_picker_does_not_publish_after_cancel_or_owner_change(qtbot, tmp_path, monkeypatch, export_ui, action):
    window, _, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog = window.manager_dialog
    destination = tmp_path / "should-not-exist.json"

    def pick(*args, **kwargs):
        if action == "cancel":
            return "", ""
        if action == "close":
            dialog.reject()
        else:
            window.naming_host.reload()
            runner.deliver(loaded(tmp_path / "catalog.json", digest="b"))
        return str(destination), "JSON files (*.json)"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", pick)
    dialog.export_button.click()
    assert not destination.exists() and export_ui == []
    if action == "close":
        assert window.manager_dialog is None
    else:
        assert dialog.export_button.isEnabled()


def test_export_existing_file_retained_with_clear_warning(qtbot, tmp_path, monkeypatch, export_ui):
    window, _, _ = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog = window.manager_dialog
    existing = tmp_path / "existing.json"
    existing.write_bytes(b"existing backup")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(existing), ""))
    dialog.export_button.click()
    qtbot.waitUntil(lambda: bool(export_ui))
    assert export_ui == [("warning", "檔案已存在。為保留原檔，請另選檔名。")]
    assert existing.read_bytes() == b"existing backup"
    assert list(tmp_path.glob(".naming-export-*")) == []


@pytest.mark.parametrize("failure", ["permissions", "partial", "flush", "fsync", "race", "serialization", "readback"])
def test_export_file_failure_never_reports_success(tmp_path, monkeypatch, failure):
    from music_renamer_gui import naming_export

    target = tmp_path / "backup.json"
    original_read = Path.read_bytes

    def fail(*args, **kwargs):
        raise OSError("injected disk failure")

    def denied(*args, **kwargs):
        raise PermissionError("injected permission denial")

    class PartialWrite:
        def __init__(self, stream):
            self.stream = stream

        def write(self, payload):
            return self.stream.write(payload[:5])

        def close(self):
            self.stream.close()

    class FlushFailure(PartialWrite):
        def write(self, payload):
            return self.stream.write(payload)

        def flush(self):
            fail()

    def invalid(*args):
        raise ValueError("injected invalid JSON serialization")

    publish = naming_export._ExportWindows.publish

    def collision(api, handle, name):
        target.write_bytes(b"race winner")
        publish(api, handle, name)

    if failure == "permissions":
        open_relative = naming_export._ExportWindows.open_relative

        def deny_creation(api, directory, name, *, create=False):
            if create:
                denied()
            return open_relative(api, directory, name)

        monkeypatch.setattr(naming_export._ExportWindows, "open_relative", deny_creation)
    elif failure in ("partial", "flush"):
        fdopen = naming_export.os.fdopen
        wrapper = PartialWrite if failure == "partial" else FlushFailure
        monkeypatch.setattr(naming_export.os, "fdopen", lambda *args: wrapper(fdopen(*args)))
    elif failure == "fsync":
        monkeypatch.setattr(naming_export.os, "fsync", fail)
    elif failure == "race":
        monkeypatch.setattr(naming_export._ExportWindows, "publish", collision)
    elif failure == "serialization":
        monkeypatch.setattr(naming_export, "serialize_naming_library", invalid)
    elif failure == "readback":
        monkeypatch.setattr(naming_export, "_read_published", fail)

    expected = {"permissions": "無法寫入", "partial": "無法寫入", "fsync": "無法寫入",
                "flush": "無法寫入", "race": "檔案已存在",
                "serialization": "無法轉成", "readback": "已發布，但無法確認"}
    with pytest.raises(naming_export.NamingExportError, match=expected[failure]):
        naming_export.write_naming_export(NamingLibrary(), target, ())
    assert list(tmp_path.glob(".naming-export-*")) == []
    if failure == "race":
        assert original_read(target) == b"race winner"
    elif failure == "readback":
        assert original_read(target).startswith(b"{")
    else:
        assert not target.exists()


def test_export_rejects_protected_path_even_when_missing(tmp_path):
    from music_renamer_gui.naming_export import NamingExportError, write_naming_export

    protected = tmp_path / "Settings.json"
    with pytest.raises(NamingExportError, match="保存應用程式設定"):
        write_naming_export(NamingLibrary(), tmp_path / "SETTINGS.JSON", (protected,))
    assert not protected.exists()



def test_export_retains_logical_builtin_default(tmp_path):
    from music_renamer_gui.naming_export import write_naming_export

    saved = NamingLibrary(revision=4)
    destination = tmp_path / "builtin-default.json"
    write_naming_export(saved, destination, ())
    imported = NamingLibraryStore(destination).load().library
    assert imported.templates == ()
    assert imported.default_template_id == "builtin.music-renamer"
    assert imported.resolve_template() == saved.resolve_template()
    assert imported.revision == 0


@pytest.mark.parametrize("destroy", [False, True])
def test_export_worker_delivery_after_manager_close(qtbot, tmp_path, monkeypatch, export_ui, destroy):
    from threading import Event
    from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool
    from shiboken6 import isValid
    from music_renamer_gui import naming_export

    window, _, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog = window.manager_dialog
    destination = tmp_path / "standalone-backup.json"
    entered, proceed = Event(), Event()
    real_write = naming_export.write_naming_export

    def paused_write(*args):
        entered.set()
        if not proceed.wait(5):
            raise AssertionError("Timed out waiting for Manager close")
        real_write(*args)

    monkeypatch.setattr(naming_export, "write_naming_export", paused_write)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(destination), ""))
    dialog.export_button.click()
    try:
        qtbot.waitUntil(entered.is_set)
        assert not dialog.export_button.isEnabled()
        if destroy:
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            assert not isValid(dialog)
        else:
            dialog.reject()
        assert window.manager_dialog is None
    finally:
        proceed.set()
        assert QThreadPool.globalInstance().waitForDone(5000)
    QApplication.processEvents()
    assert export_ui == []
    assert NamingLibraryStore(destination).load().library == NamingLibrary()
    assert len(runner.calls) == 1



@pytest.mark.parametrize("entry", ["parent", "ancestor"])
@pytest.mark.parametrize("phase", ["create", "publish", "readback"])
def test_export_directory_identity_until_readback(tmp_path, monkeypatch, entry, phase):
    from music_renamer_gui import naming_export

    parent = tmp_path / "容器" / "命名 資料夾"
    parent.mkdir(parents=True)
    selected = parent if entry == "parent" else parent.parent
    moved = selected.with_name("moved")
    existing = parent / "keep.json"
    existing.write_bytes(b"original file")
    original_stat = parent.stat()
    destination = parent / "backup.json"
    open_relative = naming_export._ExportWindows.open_relative
    attempts = []

    def try_replacement():
        try:
            selected.rename(moved)
        except PermissionError as exc:
            attempts.append(exc.winerror)
        else:
            parent.mkdir(parents=True)
            existing.write_bytes(b"replacement file")
            attempts.append("replaced")

    def create_or_open(api, directory, name, *, create=False):
        if create:
            try_replacement()
        return open_relative(api, directory, name, create=create)

    def at_phase(action):
        def wrapped(*args):
            try_replacement()
            return action(*args)
        return wrapped

    if phase == "create":
        monkeypatch.setattr(naming_export._ExportWindows, "open_relative", create_or_open)
    elif phase == "publish":
        monkeypatch.setattr(naming_export._ExportWindows, "publish", at_phase(naming_export._ExportWindows.publish))
    else:
        monkeypatch.setattr(naming_export, "_read_published", at_phase(naming_export._read_published))
    naming_export.write_naming_export(NamingLibrary(), destination, ())
    assert attempts in ([32], [5])
    assert not moved.exists()
    assert parent.stat().st_dev == original_stat.st_dev and parent.stat().st_ino == original_stat.st_ino
    assert existing.read_bytes() == b"original file"
    assert NamingLibraryStore(destination).load().library == NamingLibrary()
    assert list(parent.glob(".naming-export-*.tmp")) == []


@pytest.mark.parametrize("accept,error", [(False, True), (True, True), (False, False)])
def test_export_terminal_during_close_confirmation(qtbot, tmp_path, monkeypatch, export_ui, accept, error):
    from threading import Event
    from PySide6.QtCore import QThreadPool
    from music_renamer_gui import naming_export

    window, _, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog = window.manager_dialog
    destination = tmp_path / "backup.json"
    entered, proceed = Event(), Event()
    messages = []
    real = naming_export.write_naming_export

    def paused(*args):
        entered.set()
        assert proceed.wait(5)
        messages.append("worker")
        if error:
            raise naming_export.NamingExportError("寫入故障")
        real(*args)

    def confirm(reason):
        assert reason == "discard" and dialog.close_in_progress
        proceed.set()
        assert QThreadPool.globalInstance().waitForDone(5000)
        QApplication.processEvents()
        assert export_ui == []
        return accept

    monkeypatch.setattr(naming_export, "write_naming_export", paused)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(destination), ""))
    dialog.export_button.click()
    try:
        qtbot.waitUntil(entered.is_set)
        window.naming_host.update_rules(artist_aliases=(ArtistAliasRule("草稿", "編輯"),),
                                        title_cleanup_rules=())
        before = window.naming_host.session.state
        history = tuple(dialog._history), dialog._history_index
        monkeypatch.setattr(dialog, "_question", confirm)
        dialog.reject()
        QApplication.processEvents()
        assert destination.exists() is not error
        assert messages == ["worker"] and len(runner.calls) == 1
        if accept:
            assert window.manager_dialog is None and export_ui == []
        else:
            assert window.manager_dialog is dialog and dialog.export_button.isEnabled()
            assert export_ui == ([("warning", "寫入故障")] if error else
                                 [("info", "已匯出已儲存的命名設定。")])
            assert window.naming_host.session.state is before
            assert (tuple(dialog._history), dialog._history_index) == history
    finally:
        proceed.set()
        assert QThreadPool.globalInstance().waitForDone(5000)
        monkeypatch.setattr(dialog, "_question", lambda *args: True)



def test_export_terminal_notifications_only_deliver_once_for_current_request(qtbot, tmp_path, monkeypatch, export_ui):
    from music_renamer_gui import catalog

    window, _, runner = setup(qtbot, tmp_path, NamingLibrary())
    window._manager_requested()
    dialog = window.manager_dialog
    requests = []

    class Pool:
        @staticmethod
        def globalInstance():
            return Pool()

        def start(self, worker):
            requests.append(worker)

    monkeypatch.setattr(catalog, "QThreadPool", Pool)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "backup.json"), ""))
    before = window.naming_host.session.state
    dialog.export_button.click()
    assert not dialog.export_button.isEnabled()
    first = requests[0]
    first.signals.finished.emit(first.request, "第一次故障")
    first.signals.finished.emit(first.request, "重複故障")
    qtbot.waitUntil(lambda: bool(export_ui))
    assert export_ui == [("warning", "第一次故障")]

    dialog.export_button.click()
    second = requests[1]
    first.signals.finished.emit(first.request, "舊故障")
    QApplication.processEvents()
    assert not dialog.export_button.isEnabled()
    assert export_ui == [("warning", "第一次故障")]
    second.signals.finished.emit(second.request, "")
    second.signals.finished.emit(second.request, "重複故障")
    qtbot.waitUntil(lambda: len(export_ui) == 2)
    QApplication.processEvents()
    assert export_ui == [("warning", "第一次故障"), ("info", "已匯出已儲存的命名設定。")]
    assert dialog.export_button.isEnabled()
    assert len(requests) == 2 and len(runner.calls) == 1
    assert window.naming_host.session.state is before



def test_slice2_setup_default_action_initializes_without_import(qtbot, tmp_path, monkeypatch):
    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog = window.manager_dialog
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: pytest.fail("Unexpected file picker"))
    dialog.setup_buttons[0].click()
    assert runner.calls[-1][0].operation is Operation.INITIALIZE
    assert not controller.naming_ready
    runner.execute()
    assert controller.naming_ready
    assert NamingLibraryStore(tmp_path / "catalog.json").load().library == NamingLibrary()


@pytest.mark.parametrize("version", [1, 2, 3])
def test_slice2_unified_picker_imports_legacy_versions(qtbot, tmp_path, monkeypatch, version):
    import json

    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog = window.manager_dialog
    source = tmp_path / "not-a-format-hint.json"
    aliases = [{"source":"Synthetic A", "target":"Synthetic B"}]
    data = {"schema_version": version, "artist_aliases": aliases}
    if version >= 2:
        data["title_cleanup_rules"] = [{"type":"remove_prefix", "text":"[Synthetic]"},
                                       {"type":"remove_suffix", "text":" Demo"}]
    if version == 3:
        data["extraction_rules"] = {"artist_quoted_title":False, "title_slash_artist":True}
    source.write_text(json.dumps(data), encoding="utf-8")
    original = source.read_bytes()
    target = tmp_path / "catalog.json"
    extraction = controller.extraction_rules
    confirmed = []

    def review(preview):
        assert not target.exists() and len(runner.calls) == 1
        assert preview.selected_template_id is None
        assert source.name in preview.summary.text()
        assert f"Legacy v{version}" in preview.summary.text()
        assert "來源不含預設範本" in preview.summary.text()
        assert "藝人別名：1" in preview.summary.text()
        assert f"標題清理：{0 if version == 1 else 2}" in preview.summary.text()
        assert not preview.template_preview.toPlainText()
        assert ("來源檔含有標題擷取選項" in preview.exclusions.text()) == (version == 3)
        confirmed.append(preview.summary.text())
        preview.template_selector.setCurrentIndex(1)
        preview.confirm_button.click()
        return preview.result()

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    monkeypatch.setattr(NamingImportPreviewDialog, "exec", review)
    dialog.setup_buttons[1].click()
    qtbot.waitUntil(lambda: len(runner.calls) == 2)
    assert not target.exists() and not controller.naming_ready
    assert len(confirmed) == 1
    assert runner.calls[-1][0].operation is Operation.INITIALIZE
    runner.execute()
    stored = NamingLibraryStore(target).load().library
    assert stored.revision == 0 and stored.default_template_id == "builtin.music-renamer"
    assert stored.artist_aliases == (ArtistAliasRule("Synthetic A", "Synthetic B"),)
    assert [rule.text for rule in stored.title_cleanup_rules] == ([] if version == 1 else ["[Synthetic]", " Demo"])
    assert source.read_bytes() == original and controller.extraction_rules == extraction
    assert dialog.status_label.text() == "已成功匯入命名設定。"


@pytest.mark.parametrize("case,expected", [
    ("malformed", "invalid_document"),
    ("duplicate", "invalid_document"),
    ("unsupported_version", "unsupported_import_format"),
    ("mixed", "ambiguous_import_format"),
    ("invalid_extraction", "invalid_document"),
    ("builtin_redefinition", "invalid_document"),
])
def test_slice2_invalid_import_never_prompts_or_writes(qtbot, tmp_path, monkeypatch, case, expected):
    import json
    from music_renamer_core.naming_library import serialize_naming_library

    window, _, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog = window.manager_dialog
    source = tmp_path / "input.json"
    data = json.loads(serialize_naming_library(NamingLibrary()))
    extraction = {"artist_quoted_title":False, "title_slash_artist":True}
    if case == "unsupported_version":
        data["schema_version"] = 2
    elif case == "mixed":
        data["extraction_rules"] = extraction
    elif case == "invalid_extraction":
        data = {"schema_version":3, "artist_aliases":[], "title_cleanup_rules":[],
                "extraction_rules":extraction | {"artist_quoted_title":"false"}}
    elif case == "builtin_redefinition":
        data["templates"] = [{"id":"builtin.music-renamer", "display_name":"Overwrite", "template":"{title}"}]
    text = {"malformed":"{broken", "duplicate":'{"schema_version":1,"schema_version":1,"artist_aliases":[]}'}
    source.write_text(text.get(case,json.dumps(data)), encoding="utf-8")
    original = source.read_bytes()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    monkeypatch.setattr(NamingImportPreviewDialog, "exec", lambda *args: pytest.fail("Invalid input reached preview"))
    dialog.setup_buttons[1].click()
    qtbot.waitUntil(lambda: not window.naming_host.importing)
    assert expected in dialog.status_label.toolTip()
    assert expected not in dialog.status_label.text()
    assert "無法" in dialog.status_label.text() and len(runner.calls) == 1
    assert source.read_bytes() == original and not (tmp_path / "catalog.json").exists()


def test_slice2_detector_rejects_two_parser_matches(monkeypatch):
    from types import SimpleNamespace
    from music_renamer_core.naming_library import NamingLibraryError
    from music_renamer_gui import naming_import

    monkeypatch.setattr(naming_import, "parse_naming_library", lambda text: NamingLibrary())
    monkeypatch.setattr(naming_import, "convert_legacy_naming_settings",
                        lambda *args: SimpleNamespace(library=NamingLibrary(), retained_application_json='{"schema_version":1}'))
    with pytest.raises(NamingLibraryError) as rejected:
        naming_import._classify("{}")
    assert rejected.value.code == "ambiguous_import_format"


@pytest.mark.parametrize("action", ["placeholder", "cancel_final", "valid_target_created", "invalid_target_created",
                                   "target_reloaded", "dialog_destroyed"])
def test_slice2_confirmation_fails_closed(qtbot, tmp_path, monkeypatch, action):
    from PySide6.QtCore import QCoreApplication, QEvent

    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    dialog = window.manager_dialog
    # A rejected INITIALIZE can leave a draft. Keep the unrelated discard
    # prompt from blocking pytest-qt teardown, even when an assertion fails.
    monkeypatch.setattr(dialog, "_question", lambda *args: True)
    target = tmp_path / "catalog.json"
    src = tmp_path / "source.json"
    source_store = NamingLibraryStore(src)
    first = source_store.initialize(NamingLibrary())
    source_store.save(replace(first.library,artist_aliases=(ArtistAliasRule("A","B"),)),first.token)
    original = src.read_bytes()
    confirmed = []

    def review(preview):
        assert not target.exists()
        confirmed.append(preview)
        if action == "placeholder":
            assert not preview.confirm_button.isEnabled()
            preview.accept()
            return preview.result()
        preview.template_selector.setCurrentIndex(1)
        if action == "cancel_final":
            preview.cancel_button.click()
            return preview.result()
        if action == "valid_target_created":
            NamingLibraryStore(target).initialize(NamingLibrary())
        elif action == "invalid_target_created":
            target.write_bytes(b"{broken")
        elif action == "target_reloaded":
            window.naming_host.reload()
            runner.execute()
        elif action == "dialog_destroyed":
            preview.confirm_button.click()
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            return NamingImportPreviewDialog.DialogCode.Accepted
        preview.confirm_button.click()
        return preview.result()

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(src), ""))
    monkeypatch.setattr(NamingImportPreviewDialog, "exec", review)
    dialog.setup_buttons[1].click()
    qtbot.waitUntil(lambda: not window.naming_host.importing)
    assert not controller.naming_ready and src.read_bytes() == original
    if action.endswith("_target_created"):
        expected = target.read_bytes()
        assert runner.calls[-1][0].operation is Operation.INITIALIZE
        result = runner.execute()
        assert result.failure.code == "already_exists" and target.read_bytes() == expected
        assert "無法覆寫" in dialog.status_label.text() and not controller.naming_ready
    else:
        assert not any(call[0].operation is Operation.INITIALIZE for call in runner.calls)
        assert not target.exists()
    assert len(confirmed) == 1



@pytest.mark.parametrize("invalid", [False, True])
def test_slice2_known_existing_catalog_never_admits_import(qtbot, tmp_path, monkeypatch, invalid):
    target = tmp_path / "catalog.json"
    if invalid:
        target.write_bytes(b"{broken")
    else:
        NamingLibraryStore(target).initialize(NamingLibrary())
    original = target.read_bytes()
    runner = Runner()
    controller = ApplicationController(naming_readiness=NamingReadiness.PENDING)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.start_naming_startup(catalog_path=target, runner=runner)
    runner.execute()
    window._manager_requested()
    dialog = window.manager_dialog
    assert all(button.isHidden() for button in dialog.setup_buttons)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: pytest.fail("Import picker opened"))
    dialog._import()
    assert len(runner.calls) == 1 and target.read_bytes() == original


def test_import_preview_uses_original_snapshot_and_runs_once(qtbot, tmp_path, monkeypatch):
    window, controller, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    manager = window.manager_dialog
    source = tmp_path / "snapshot.json"
    original = NamingLibrary(
        revision=7,
        templates=(TemplateDefinition("custom.source", "Source <b>literal</b>", "{artist} - {title}"),
                   TemplateDefinition("custom.destination", "Destination", "{title}")),
        default_template_id="custom.source",
        artist_aliases=(ArtistAliasRule("Before", "Snapshot"),),
        title_cleanup_rules=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "[A]"),
                             TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, "[B]")),
    )
    from music_renamer_core.naming_library import serialize_naming_library
    source.write_text(serialize_naming_library(original), encoding="utf-8")
    target = tmp_path / "catalog.json"
    read_calls = []
    original_load = NamingImportReader.load

    def load(reader):
        read_calls.append(reader)
        return original_load(reader)

    def review(preview):
        assert len(read_calls) == 1 and not target.exists()
        assert preview.selected_template_id is None
        assert "snapshot.json" in preview.summary.text()
        assert "Library v1" in preview.summary.text()
        assert "自訂範本：2" in preview.summary.text()
        assert "藝人別名：1" in preview.summary.text()
        assert "標題清理：2" in preview.summary.text()
        assert "來源預設範本：Source <b>literal</b> (custom.source)" in preview.template_preview.toPlainText()
        assert "Source <b>literal</b>\n{artist} - {title}" in preview.template_preview.toPlainText()
        source.write_text("changed after preview", encoding="utf-8")
        reader = window.naming_host.import_reader
        manager._finish_import(reader, reader.terminal_notices[-1])
        assert window.naming_host.importing and len(runner.calls) == 1
        preview.template_selector.setCurrentIndex(preview.template_selector.findData("custom.destination"))
        preview.confirm_button.click()
        return preview.result()

    monkeypatch.setattr(NamingImportReader, "load", load)
    monkeypatch.setattr(NamingImportPreviewDialog, "exec", review)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    manager.setup_buttons[1].click()
    qtbot.waitUntil(lambda: not window.naming_host.importing)
    assert len(read_calls) == 1 and len(runner.calls) == 2
    assert runner.calls[-1][0].operation is Operation.INITIALIZE
    runner.execute()
    assert controller.naming_ready
    assert NamingLibraryStore(target).load().library == replace(
        original, revision=0, default_template_id="custom.destination"
    )


def test_import_preview_large_library_scrolls_and_return_is_cancel(qtbot, tmp_path):
    from PySide6.QtCore import Qt
    from music_renamer_core.naming_library import serialize_naming_library

    templates = tuple(
        TemplateDefinition(f"custom.preview-{index}", f"Preview template {index} " + "long " * 22, "{title}")
        for index in range(256)
    )
    source = tmp_path / "large.json"
    source.write_text(serialize_naming_library(NamingLibrary(templates=templates)), encoding="utf-8")
    preview = NamingImportPreviewDialog(NamingImportReader(source).load())
    qtbot.addWidget(preview)
    preview.show()
    qtbot.waitUntil(lambda: preview.template_preview.verticalScrollBar().maximum() > 0)
    assert preview.template_preview.isReadOnly()
    assert templates[-1].display_name in preview.template_preview.toPlainText()
    preview.template_preview.verticalScrollBar().setValue(preview.template_preview.verticalScrollBar().maximum())
    assert preview.template_preview.verticalScrollBar().value() > 0
    assert preview.width() < 900 and preview.height() < 600
    assert preview.cancel_button.isDefault() and not preview.confirm_button.isEnabled()
    preview.template_selector.setCurrentIndex(preview.template_selector.findData(templates[-1].id))
    assert preview.selected_template_id == templates[-1].id
    assert preview.confirm_button.isEnabled() and preview.cancel_button.isDefault()
    qtbot.keyClick(preview, Qt.Key.Key_Return)
    assert not preview.isVisible()
    assert preview.result() == NamingImportPreviewDialog.DialogCode.Rejected


@pytest.mark.parametrize("code", ["unsupported_path", "unsupported_filesystem"])
def test_import_unsupported_locations_show_ntfs_hint(qtbot, tmp_path, monkeypatch, code):
    window, _, runner = setup(qtbot, tmp_path)
    window._manager_requested()
    manager = window.manager_dialog
    imported = Runner()
    monkeypatch.setattr(NamingImportPreviewDialog, "exec", lambda *args: pytest.fail("Path reached preview"))
    manager.begin_import(tmp_path / "source.json", runner=imported)
    imported.deliver(code=code)
    qtbot.waitUntil(lambda: not window.naming_host.importing)
    assert "固定本機的 NTFS 磁碟" in manager.status_label.text()
    assert code in manager.status_label.toolTip()
    assert len(runner.calls) == 1 and not (tmp_path / "catalog.json").exists()


@pytest.mark.parametrize("extra_count", [0, 255])
@pytest.mark.parametrize("long_default", [False, True])
def test_import_preview_source_default_remains_readable(qtbot, tmp_path, extra_count, long_default):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from music_renamer_core.naming_library import serialize_naming_library

    name = "Long title segment " * 100 + "END OF SOURCE NAME" if long_default else "Source <b>literal</b>"
    pattern = "{title}" + "longliteral" * 150 if long_default else "{title}"
    default = TemplateDefinition("custom.source-end", name, pattern)
    templates = (default,) + tuple(
        TemplateDefinition(f"custom.extra-{number}", f"Template {number}", "{title}")
        for number in range(extra_count)
    )
    source = tmp_path / "source.json"
    source.write_text(serialize_naming_library(
        NamingLibrary(templates=templates, default_template_id=default.id)
    ), encoding="utf-8")

    preview = NamingImportPreviewDialog(NamingImportReader(source).load())
    qtbot.addWidget(preview)
    preview.resize(400, 280)
    preview.show()
    assert (preview.width(), preview.height()) == (400, 280)
    editor = preview.template_preview
    assert editor.isReadOnly()
    assert editor.toPlainText().startswith(f"來源預設範本：{name} ({default.id})\n")
    assert pattern in editor.toPlainText()
    editor.moveCursor(QTextCursor.MoveOperation.Start)
    assert editor.find(f"({default.id})")
    if long_default:
        assert len(name) == 1918
        assert editor.verticalScrollBar().value() > 0
    assert editor.viewport().rect().contains(editor.cursorRect().center())

    assert preview.selected_template_id is None
    assert not preview.confirm_button.isEnabled()
    preview.template_selector.setCurrentIndex(preview.template_selector.findData(default.id))
    assert preview.selected_template_id == default.id
    assert preview.confirm_button.isEnabled()
    assert preview.cancel_button.isDefault()
    for button in (preview.confirm_button, preview.cancel_button):
        assert button.isVisible()
        assert preview.rect().contains(button.mapTo(preview, button.rect().bottomRight()))
        assert button.mapTo(preview, button.rect().topLeft()).y() > editor.geometry().bottom()
    preview.template_selector.setFocus()
    qtbot.keyClick(preview.template_selector, Qt.Key.Key_Return)
    assert preview.result() != preview.DialogCode.Accepted
    if preview.isVisible():
        qtbot.keyClick(preview, Qt.Key.Key_Escape)
    assert not preview.isVisible()
    assert preview.result() == preview.DialogCode.Rejected

"""Configuration-only cross-Host coverage: no audio, media execution or real APPDATA."""

from dataclasses import replace

import pytest

from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary
from music_renamer_core.naming_library import TemplateDefinition
from music_renamer_core.normalization import ArtistAliasRule
from music_renamer_gui.naming_session import NamingSessionError, Operation
from test_gui_naming_foundation import foundation, save_notice


def test_manager_newer_reload_permanently_invalidates_old_review(foundation):
    app, manager, ar, mr, _, _ = foundation
    notice, first = save_notice(foundation)
    old_intent = app.review_committed_library_change(notice)
    ar.finish(first)
    active = app.controller.naming_configuration
    assert app.reviewed_library is first
    second = LoadedNamingLibrary(replace(first.library, revision=2,
        artist_aliases=(ArtistAliasRule("Raw", "New Artist"),)),
        LibraryToken(first.token.path, 2, "d" * 64))
    saves = sum(call[0].operation is Operation.SAVE for call in mr.calls)
    manager.reload()
    assert app.reviewed_library is None
    mr.finish(second)
    assert app.reviewed_library is None
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        app.adopt_selection_sources(old_intent)
    assert app.controller.naming_configuration is active
    assert sum(call[0].operation is Operation.SAVE for call in mr.calls) == saves
    # Even a return to the original token must not erase the intervening update.
    manager.reload()
    mr.finish(first)
    assert app.reviewed_library is None
    # Only a fresh, Application-owned read can restore adoption eligibility.
    new_intent = app.reload_selection_sources()
    ar.finish(app.session.state.binding)
    ar.finish(second)
    app.adopt_selection_sources(new_intent)
    assert app.controller.naming_configuration.library is second
    assert all(call[0].operation is Operation.LOAD for call in ar.calls)


@pytest.mark.parametrize("change", ["same_token", "same_revision_bytes", "missing", "failed", "sealed", "history_expired"])
def test_review_manager_checkpoint_uses_full_token_and_retained_history(foundation, change):
    from music_renamer_core.naming_library_store import MissingNamingLibrary
    from music_renamer_gui.naming_close import commit_naming_close

    app, manager, ar, mr, _, _ = foundation
    notice, first = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    ar.finish(first)
    if change == "sealed":
        assert commit_naming_close(manager.close_preflight())
    else:
        count = 33 if change == "history_expired" else 1
        for _ in range(count):
            manager.reload()
            if change == "missing":
                mr.finish(MissingNamingLibrary(first.token.path))
            elif change == "failed":
                mr.finish(code="permission_denied")
            else:
                token = replace(first.token, sha256="e" * 64) if change == "same_revision_bytes" else first.token
                mr.finish(LoadedNamingLibrary(first.library, token))
    if change == "same_token":
        assert app.reviewed_library is first
        app.adopt_selection_sources(identity)
    else:
        assert app.reviewed_library is None
        with pytest.raises(NamingSessionError, match="selection_review_required"):
            app.adopt_selection_sources(identity)


def test_application_can_adopt_external_update_without_manager_token_equality(foundation):
    app, manager, ar, _, _, _ = foundation
    notice, first = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    second = LoadedNamingLibrary(replace(first.library, revision=2,
        artist_aliases=(ArtistAliasRule("Raw", "External Artist"),)),
        LibraryToken(first.token.path, 2, "f" * 64))
    ar.finish(second)
    assert manager.session.state.library.token != second.token
    assert app.reviewed_library is second
    app.adopt_selection_sources(identity)
    assert app.controller.artist_alias_rules == second.library.artist_aliases


def test_manager_observation_change_while_application_load_is_pending(foundation):
    app, manager, ar, mr, _, _ = foundation
    notice, first = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    manager.reload()
    mr.finish(replace(first, token=replace(first.token, sha256="f" * 64)))
    ar.finish(first)
    assert app.reviewed_library is None
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        app.adopt_selection_sources(identity)


def test_reentrant_reload_delivery_cannot_resurrect_old_review(foundation):
    app, manager, ar, mr, _, _ = foundation
    notice, first = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    ar.finish(first)
    second = replace(first, token=replace(first.token, sha256="e" * 64))
    attempts = []

    def observer():
        if manager.session.state.pending is None:
            attempts.append(app.reviewed_library)
            with pytest.raises(NamingSessionError, match="selection_review_required"):
                app.adopt_selection_sources(identity)

    manager.changed.connect(observer)
    manager.reload()
    mr.finish(second)
    manager.reload()
    mr.finish(first)
    manager.changed.disconnect(observer)
    assert attempts == [None, None]


def test_adoption_rejects_close_accepted_in_second_owner_callback(foundation):
    from music_renamer_gui.controller import NamingReadiness

    app, _, ar, mr, _, current = foundation
    notice, first = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    ar.finish(first)
    before = app.controller.__dict__.copy()
    state, calls = app.session.state, (len(ar.calls), len(mr.calls))
    ownership_calls, closes = [], []

    def owner():
        ownership_calls.append(True)
        if len(ownership_calls) == 2:
            closes.append(app.request_close())
        return True

    current[0] = owner
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        app.adopt_selection_sources(identity)
    current[0] = True
    assert closes == [True] and len(ownership_calls) == 2
    assert app.controller.__dict__ == before
    assert app.controller.naming_readiness is NamingReadiness.PENDING
    assert app.session.state is state
    assert (len(ar.calls), len(mr.calls)) == calls
    assert not app.selection_owner_available


def test_adoption_after_coordinated_close_veto_remains_valid(foundation):
    from music_renamer_gui.naming_close import commit_naming_close

    app, manager, ar, mr, _, current = foundation
    notice, first = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    ar.finish(first)
    manager.edit("custom.one", "Unsaved Manager draft", "draft {title}")
    checks = app.close_preflight(), manager.close_preflight()
    draft, calls = manager.session.state.library_draft, (len(ar.calls), len(mr.calls))
    ownership_calls, closes = [], []

    def owner():
        ownership_calls.append(True)
        if len(ownership_calls) == 2:
            current[0] = True  # coordinator validates without recursively invoking this callback
            closes.append(commit_naming_close(*checks))
        return True

    current[0] = owner
    app.adopt_selection_sources(identity)
    assert closes == [False] and len(ownership_calls) == 2
    assert app.controller.naming_configuration.library is first
    assert app.selection_owner_available and manager.terminal_owner_available
    assert manager.session.state.library_draft is draft
    assert (len(ar.calls), len(mr.calls)) == calls


@pytest.mark.parametrize("change", [
    "generation", "revision", "intent", "application_pending", "manager_pending",
    "manager_stale", "manager_sealed", "manager_unknown", "application_sealed",
])
def test_adoption_final_admission_rejects_callback_invalidation(foundation, change):
    from music_renamer_gui.controller import NamingReadiness
    from music_renamer_gui.naming_close import commit_naming_close
    from music_renamer_gui.naming_session import Outcome

    app, manager, ar, mr, _, current = foundation
    notice, first = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    ar.finish(first)
    active = app.controller.naming_configuration
    ownership_calls, after = [], []

    def owner():
        ownership_calls.append(True)
        if len(ownership_calls) == 2:
            current[0] = True
            if change == "generation":
                app.controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new owner state")
            elif change == "revision":
                app.controller.set_template_text("newer {title}")
            elif change == "intent":
                assert app.reload_selection_sources() != identity
            elif change == "application_pending":
                app.session.load_library()
            elif change == "manager_pending":
                manager.reload()
            elif change == "manager_stale":
                manager.reload()
                mr.finish(replace(first, token=replace(first.token, sha256="d" * 64)))
            elif change == "manager_sealed":
                assert commit_naming_close(manager.close_preflight())
            elif change == "application_sealed":
                assert commit_naming_close(app.close_preflight())
            else:
                manager.edit("custom.one", "Uncertain write", "uncertain {title}")
                manager.save()
                mr.finish(code="commit_outcome_unknown", outcome=Outcome.UNKNOWN)
            after.append((app.controller.__dict__.copy(), app.session.state,
                          manager.session.state, len(ar.calls), len(mr.calls)))
        return True

    current[0] = owner
    with pytest.raises(NamingSessionError, match="selection_review_required"):
        app.adopt_selection_sources(identity)
    current[0] = True
    assert len(ownership_calls) == 2
    assert app.controller.naming_configuration is active
    assert (app.controller.__dict__, app.session.state, manager.session.state,
            len(ar.calls), len(mr.calls)) == after[0]
    # Deliver legitimate callback-created reads; do not abandon pending receivers.
    if change == "intent":
        ar.finish(app.session.state.binding)
        ar.finish(first)
    elif change == "application_pending":
        ar.finish(first)
    elif change == "manager_pending":
        mr.finish(first)


def test_adoption_is_rejected_inside_close_reservation_without_sealing(foundation):
    from music_renamer_gui.naming_close import commit_naming_close

    app, manager, ar, mr, _, current = foundation
    notice, first = save_notice(foundation)
    identity = app.review_committed_library_change(notice)
    ar.finish(first)
    manager.edit("custom.one", "Dirty draft vetoes Close", "draft {title}")
    checks = app.close_preflight(), manager.close_preflight()
    before, calls = app.controller.__dict__.copy(), (len(ar.calls), len(mr.calls))
    attempts = []

    def owner():
        with pytest.raises(NamingSessionError, match="busy"):
            app.adopt_selection_sources(identity)
        attempts.append(True)
        return True

    current[0] = owner
    assert not commit_naming_close(*checks)
    current[0] = True
    assert attempts == [True] and app.controller.__dict__ == before
    assert (len(ar.calls), len(mr.calls)) == calls
    app.adopt_selection_sources(identity)
    assert app.controller.naming_configuration.library is first


# Native tests below use only JSON settings. No media reader/executor is allowed.
@pytest.fixture(autouse=True)
def forbid_media(monkeypatch):
    from music_renamer_core import MutagenMetadataReader, RenameExecutor, UndoExecutor

    def forbidden(*args, **kwargs):
        raise AssertionError("Media IO/execution is outside this configuration test")

    monkeypatch.setattr(MutagenMetadataReader, "read", forbidden)
    monkeypatch.setattr(RenameExecutor, "execute", forbidden)
    monkeypatch.setattr(UndoExecutor, "undo", forbidden)


@pytest.fixture
def native_window(qtbot, tmp_path, monkeypatch):
    from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
    from music_renamer_core.naming_library_store import NamingLibraryStore, NamingLibraryStoreError
    from music_renamer_gui.controller import ApplicationController, NamingReadiness
    from music_renamer_gui.main_window import MainWindow
    from music_renamer_gui.naming_binding import NamingBindingStore, NamingBinding, NamingMode, MissingNamingBinding
    from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner
    from music_renamer_gui.settings import ApplicationSettingsStore, ApplicationSettings, ExtractionRuleConfig

    monkeypatch.setenv("APPDATA", str(tmp_path / "private-appdata"))
    lp, bp, sp = (tmp_path / name for name in ("library.json", "binding.json", "local-settings.json"))
    initial = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "{artist} - {title}"),),
                            artist_aliases=(ArtistAliasRule("Raw", "Old Artist"),))
    NamingLibraryStore(lp).initialize(initial)
    NamingBindingStore(bp).save(NamingBinding(NamingMode.SHARED, str(lp), "custom.one"), MissingNamingBinding(bp))
    local = ApplicationSettings(artist_aliases=(ArtistAliasRule("Local", "Local Artist"),),
                                extraction_rules=ExtractionRuleConfig(True, False))
    ApplicationSettingsStore(sp).save(local)
    originals = (bp.read_bytes(), sp.read_bytes())
    calls, fault = [], [False]

    class RecordedStore(NamingLibraryStore):
        def load(self):
            calls.append("load")
            return super().load()

        def save(self, candidate, expected_token, **kwargs):
            calls.append("save")
            result = super().save(candidate, expected_token, **kwargs)
            if fault[0]:
                raise NamingLibraryStoreError("commit_outcome_unknown", "verify", self.path)
            return result

    def start():
        c = ApplicationController(application_settings=ApplicationSettingsStore(sp).load())
        runner = ThreadPoolStoreRunner(library_factory=RecordedStore)
        w = MainWindow(c, manager_runner=ThreadPoolStoreRunner(library_factory=RecordedStore))
        qtbot.addWidget(w)
        w._confirm_unresolved_exit = lambda: True
        w.start_naming_startup(binding_path=bp, runner=runner)
        qtbot.waitUntil(lambda: c.naming_readiness is NamingReadiness.SHARED_READY, timeout=15000)
        return w

    window = start()
    window._manager_requested()
    manager, dialog = window.manager_host, window.manager_dialog
    dialog._ask = lambda _: True
    qtbot.waitUntil(lambda: manager.session.state.pending is None, timeout=15000)
    yield window, dialog, manager, calls, fault, lp, bp, sp, originals, start
    assert manager.session.state.pending is None and window.naming_host.session.state.pending is None
    if window.manager_dialog is not None:
        dialog._ask = lambda _: True
        dialog.reject()
    window.close()


def edit_shared_forms(dialog, *, combined=False):
    from music_renamer_core.normalization import TitleCleanupRuleKind
    from test_gui_shared_rules_editor import add_cleanup
    from test_gui_template_manager import select

    select(dialog, "custom.one")
    dialog.alias_editor.table.item(0, 1).setText("新版藝人")
    add_cleanup(dialog, " Intro ")
    add_cleanup(dialog, " (Live)", TitleCleanupRuleKind.REMOVE_SUFFIX)
    dialog.cleanup_editor.up_button.click()
    if combined:
        dialog.name_edit.setText("Combined")
        dialog.template_edit.setText("【{artist}】 {title}")


@pytest.mark.parametrize("combined,choice", [(False, "adopt"), (True, "adopt"), (True, "later"), (True, "cancel")])
def test_native_rules_forms_review_adoption_snapshot_and_restart(native_window, qtbot, tmp_path, monkeypatch, combined, choice):
    from music_renamer_core.naming_library_store import NamingLibraryStore
    from music_renamer_gui.controller import NamingReadiness
    from music_renamer_gui.workers import ScanResult
    from test_gui_naming_selection import seed_plan_and_undo

    window, dialog, manager, calls, _, lp, bp, sp, originals, start = native_window
    c, app = window.controller, window.naming_host
    if combined:
        window.template_edit.setText("working {title}")
    plan, undo = seed_plan_and_undo(c, tmp_path)
    old_request = c.begin_scan()  # mock planning boundary: never run a media worker
    c.latest_preflight = object()
    active, revision, generation, extraction = c.naming_configuration, c.input_revision, c.naming_generation, c.extraction_rules
    edit_shared_forms(dialog, combined=combined)
    changes, original = [], manager.update_forms

    def update(**kwargs):
        changes.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(manager, "update_forms", update)
    dialog.save_button.click()
    qtbot.waitUntil(lambda: app.reviewed_library is not None, timeout=15000)
    reviewed = app.reviewed_library
    assert len(changes) == 1 and calls.count("save") == 1
    assert reviewed.token == NamingLibraryStore(lp).load().token
    assert c.naming_configuration is active and c.artist_alias_rules == active.library.library.artist_aliases
    assert c.title_cleanup_rules == () and c.input_revision == revision
    assert c.naming_readiness is NamingReadiness.PENDING
    assert c.active_plan is None and c.latest_preflight is None and c.undoable_execution is undo
    assert not c.finish_scan(ScanResult(old_request.task_id, old_request.revision, (), plan))
    assert old_request.normalization.title_cleanup_rules == ()
    assert old_request.normalization.artist_alias_rules == active.library.library.artist_aliases
    assert not c.accept_plan(plan, revision=revision, naming_generation=generation)
    dialog.reject()
    monkeypatch.setattr(window, "_confirm_adoption", lambda _: choice)
    window._adoption_requested()
    if choice != "adopt":
        assert c.naming_configuration is active and c.template_text == "working {title}"
        assert c.input_revision == revision and c.naming_readiness is NamingReadiness.PENDING
        monkeypatch.setattr(window, "_confirm_adoption", lambda _: "adopt")
        window._adoption_requested()
    assert c.naming_configuration.library is reviewed and c.input_revision == revision + 1
    assert c.artist_alias_rules == reviewed.library.artist_aliases
    assert c.title_cleanup_rules == reviewed.library.title_cleanup_rules
    assert [r.text for r in c.title_cleanup_rules] == [" (Live)", " Intro "]
    assert c.template_text == reviewed.library.resolve_template("custom.one").template
    assert c.extraction_rules == extraction and c.undoable_execution is undo
    next_request = c.begin_scan()
    assert next_request.normalization.artist_alias_rules == c.artist_alias_rules
    assert next_request.normalization.title_cleanup_rules == c.title_cleanup_rules
    assert next_request.normalization.extraction_rules == extraction
    c.finish_scan(ScanResult(next_request.task_id, next_request.revision))
    assert (bp.read_bytes(), sp.read_bytes()) == originals
    assert window.close()
    restarted = start()
    assert restarted.controller.artist_alias_rules == c.artist_alias_rules
    assert restarted.controller.title_cleanup_rules == c.title_cleanup_rules
    assert restarted.controller.template_text == c.template_text
    assert (bp.read_bytes(), sp.read_bytes()) == originals
    assert restarted.close()


def test_native_invalid_combined_forms_have_zero_mutation(native_window):
    from test_gui_shared_rules_editor import add_alias

    window, dialog, manager, calls, _, lp, bp, sp, originals, _ = native_window
    edit_shared_forms(dialog, combined=True)
    add_alias(dialog, "Raw", "Conflicting target")
    state, active, raw = manager.session.state, window.controller.naming_configuration, lp.read_bytes()
    dialog.save_button.click()
    assert "invalid_artist_aliases" in dialog.status_label.text()
    assert manager.session.state is state and window.controller.naming_configuration is active
    assert calls.count("save") == 0 and lp.read_bytes() == raw
    assert (bp.read_bytes(), sp.read_bytes()) == originals


@pytest.mark.parametrize("unknown", [False, True])
def test_native_stale_and_unknown_do_not_retry_or_adopt(native_window, qtbot, unknown):
    from music_renamer_core.naming_library_store import NamingLibraryStore
    from music_renamer_gui.controller import NamingReadiness
    from music_renamer_gui.naming_session import Outcome

    window, dialog, manager, calls, fault, lp, bp, sp, originals, _ = native_window
    store = NamingLibraryStore(lp)
    edit_shared_forms(dialog)
    base = manager.session.state.library.token
    if unknown:
        fault[0] = True  # real successful publication, injected verification uncertainty
    else:
        external = store.load()
        store.save(external.library.add_template(
            TemplateDefinition("custom.external", "External", "{title}")), external.token)
    before = lp.read_bytes()
    dialog.save()
    qtbot.waitUntil(lambda: manager.session.state.pending is None, timeout=15000)
    assert manager.last_result.outcome is (Outcome.UNKNOWN if unknown else Outcome.NOT_COMMITTED)
    assert window.controller.naming_readiness is NamingReadiness.BLOCKED
    assert window.naming_host.reviewed_library is None and manager.session.state.reconciliations
    assert manager.session.state.library_draft.base_token == base
    if not unknown:
        assert lp.read_bytes() == before and "custom.external" in [t.id for t in store.load().library.templates]
    dialog.save()
    assert calls.count("save") == 1
    dialog.reload()
    qtbot.waitUntil(lambda: manager.session.state.pending is None, timeout=15000)
    assert calls.count("save") == 1 and manager.session.state.reconciliations
    assert manager.last_result.request.operation is Operation.LOAD and manager.last_result.request.reconciliation
    assert window.naming_host.reviewed_library is None
    assert (bp.read_bytes(), sp.read_bytes()) == originals


def test_native_external_update_is_adopted_from_application_read(qapp, tmp_path):
    from music_renamer_core.naming_library import NamingLibrary
    from music_renamer_core.naming_library_store import NamingLibraryStore
    from music_renamer_gui.controller import ApplicationController
    from music_renamer_gui.naming_application import NamingApplicationHost
    from music_renamer_gui.naming_binding import NamingBindingStore, NamingBinding, NamingMode, MissingNamingBinding
    from music_renamer_gui.template_manager import TemplateManagerHost
    from test_gui_naming_foundation import Runner

    path, bp = tmp_path / "library.json", tmp_path / "binding.json"
    store = NamingLibraryStore(path)
    store.initialize(NamingLibrary())
    binding_store = NamingBindingStore(bp)
    binding_store.save(NamingBinding(NamingMode.SHARED, str(path), "builtin.music-renamer"), MissingNamingBinding(bp))
    binding_bytes = bp.read_bytes()
    ar, mr = Runner(), Runner()
    app = NamingApplicationHost(ApplicationController(), binding_path=bp, runner=ar)
    app.start()
    ar.finish(binding_store.load())
    ar.finish(store.load())
    manager = TemplateManagerHost(library_path=path, binding_path=bp, runner=mr)
    manager.reload()
    mr.finish(store.load())
    app.register_template_manager(manager)
    manager.update_rules(artist_aliases=(ArtistAliasRule("Raw", "Manager A"),), title_cleanup_rules=())
    manager.save()
    request = mr.calls[-1][0]
    first = store.save(request.candidate, request.expected)
    mr.finish(first)
    notice = manager.terminal_notices[-1]
    # A separate writer legally commits B before Application services its LOAD.
    second = store.save(replace(first.library, artist_aliases=(ArtistAliasRule("Raw", "External B"),)), first.token)
    identity = app.review_committed_library_change(notice)
    ar.finish(store.load())
    assert app.reviewed_library.token == second.token != manager.session.state.library.token
    app.adopt_selection_sources(identity)
    assert app.controller.artist_alias_rules == second.library.artist_aliases
    assert bp.read_bytes() == binding_bytes
    app.request_close()
    ar.calls.clear()
    mr.calls.clear()

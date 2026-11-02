"""Startup ownership, fail-closed activation and production window wiring."""

from dataclasses import replace
from datetime import datetime, timezone
from threading import Event, get_ident
from uuid import uuid4
from weakref import ref

import pytest
from PySide6.QtCore import QTimer

from music_renamer_core import (
    ArtistAliasRule, ExecutionResult, PreflightResult, RenamePlan, RenamePlanItem,
    RenameStatus, TransactionOutcome,
    TitleCleanupRule, TitleCleanupRuleKind,
)
from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
)
from music_renamer_gui.controller import (
    ApplicationController, BusyTask, NamingConfigurationSnapshot, NamingReadiness,
    PreflightDisposition,
)
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_application import NamingApplicationHost
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, MissingNamingBinding, NamingBinding,
    NamingBindingStore, NamingMode,
)
from music_renamer_gui.naming_session import (
    Outcome, Resource, StoreFailure, StoreResult, SubmissionRejected,
)
from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner
from music_renamer_gui.settings import ExtractionRuleConfig
from music_renamer_gui.workers import PreflightWorkerResult


class Runner:
    def __init__(self):
        self.calls = []

    def submit(self, request, cancellation, callback):
        self.calls.append((request, cancellation, callback))

    def deliver(self, observation=None, *, code=None, index=-1):
        request, _, callback = self.calls[index]
        result = StoreResult(request, Outcome.READ_ONLY, observation,
                             StoreFailure(code, "load", request.path) if code else None)
        callback(result)
        return result


def setup_host(tmp_path, *, controller=None, owner_current=None):
    runner = Runner()
    controller = controller or ApplicationController(extraction_rules=ExtractionRuleConfig(True, False))
    host = NamingApplicationHost(controller, binding_path=tmp_path / "binding.json",
                                 runner=runner, owner_current=owner_current)
    host.start()
    return host, controller, runner


def shared(tmp_path, selected="custom.one"):
    path = tmp_path / "library.json"
    return LoadedNamingBinding(NamingBinding(NamingMode.SHARED, str(path), selected),
                               BindingToken(tmp_path / "binding.json", "a" * 64))


def library(tmp_path):
    lib = NamingLibrary(templates=(TemplateDefinition("custom.one", "One", "【{artist}】 {title}"),),
        artist_aliases=(ArtistAliasRule("Raw", "Artist"),),
        title_cleanup_rules=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "Prefix "),))
    return LoadedNamingLibrary(lib, LibraryToken(tmp_path / "library.json", 0, "b" * 64))


@pytest.mark.parametrize("explicit", [False, True])
def test_missing_or_explicit_legacy(qtbot, tmp_path, explicit):
    host, controller, runner = setup_host(tmp_path)
    assert controller.naming_readiness is NamingReadiness.PENDING
    observation = (LoadedNamingBinding(NamingBinding(), BindingToken(host.session.binding_path, "a" * 64))
                   if explicit else MissingNamingBinding(host.session.binding_path))
    runner.deliver(observation)
    assert controller.naming_readiness is NamingReadiness.LEGACY_READY
    assert len(runner.calls) == 1
    assert not list(tmp_path.iterdir())
    assert host.request_close()


def test_shared_atomic_startup(qtbot, tmp_path):
    host, controller, runner = setup_host(tmp_path)
    old_revision = controller.input_revision
    runner.deliver(shared(tmp_path))
    assert controller.naming_readiness is NamingReadiness.PENDING
    assert runner.calls[-1][0].resource is Resource.LIBRARY
    runner.deliver(library(tmp_path))
    assert controller.naming_readiness is NamingReadiness.SHARED_READY
    assert controller.input_revision == old_revision + 1
    assert controller.template_text == "【{artist}】 {title}"
    assert controller.artist_alias_rules == library(tmp_path).library.artist_aliases
    assert controller.title_cleanup_rules == library(tmp_path).library.title_cleanup_rules
    assert controller.extraction_rules == ExtractionRuleConfig(True, False)
    assert host.session.state.library_draft is None
    assert host.request_close()


@pytest.mark.parametrize("resource", [Resource.BINDING, Resource.LIBRARY])
@pytest.mark.parametrize("code", ["invalid_document", "unsupported_schema", "permission_denied", "io_error"])
def test_source_failure_no_fallback(qtbot, tmp_path, resource, code):
    host, controller, runner = setup_host(tmp_path)
    if resource is Resource.LIBRARY:
        runner.deliver(shared(tmp_path))
    revision = controller.input_revision
    runner.deliver(code=code)
    assert controller.naming_readiness is NamingReadiness.BLOCKED
    assert controller.naming_error == code
    assert controller.naming_configuration is None
    assert controller.input_revision == revision
    assert controller.template_validation.is_valid
    controller.select_folder(tmp_path)
    assert controller.begin_scan() is None
    assert controller.begin_preflight() is None
    assert controller.begin_execution(runner.calls[-1][0].operation_id, allow_warnings=False) is None
    assert host.request_close()


@pytest.mark.parametrize("missing_library", [True, False])
def test_missing_library_or_selected_id(qtbot, tmp_path, missing_library):
    host, controller, runner = setup_host(tmp_path)
    runner.deliver(shared(tmp_path, selected="custom.absent"))
    runner.deliver(MissingNamingLibrary(tmp_path / "library.json") if missing_library else library(tmp_path))
    assert controller.naming_readiness is NamingReadiness.BLOCKED
    assert controller.naming_configuration is None
    assert host.request_close()


def test_foreign_duplicate_and_stale(qtbot, tmp_path):
    host, controller, runner = setup_host(tmp_path)
    request = runner.calls[0][0]
    foreign = replace(request, operation_id=uuid4())
    assert not host.receive(StoreResult(foreign, Outcome.READ_ONLY, MissingNamingBinding(foreign.path)))
    assert host.session.state.pending == request
    controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new intent")
    before = dict(vars(controller))
    result = runner.deliver(shared(tmp_path))
    assert len(runner.calls) == 1
    assert controller.naming_readiness is NamingReadiness.BLOCKED
    assert vars(controller) == before
    assert result in host.session.state.outcomes
    assert not host.receive(result)
    assert host.request_close()


@pytest.mark.parametrize("reason", ["owner", "generation", "busy"])
def test_no_obsolete_activation(qtbot, tmp_path, reason):
    current = [True]
    host, controller, runner = setup_host(tmp_path, owner_current=lambda: current[0])
    runner.deliver(shared(tmp_path))
    if reason == "owner":
        current[0] = False
    elif reason == "generation":
        host.session.set_binding_draft(shared(tmp_path).binding)
    else:
        controller.set_busy_task(BusyTask.UNDOING)
    before = dict(vars(controller))
    runner.deliver(library(tmp_path))
    assert controller.naming_configuration is None
    if reason == "busy":
        assert controller.naming_readiness is NamingReadiness.BLOCKED
        assert controller.naming_error == "media_busy"
    else:
        assert vars(controller) == before
    assert host.session.state.pending is None
    assert host.request_close()


@pytest.mark.parametrize("resource", [Resource.BINDING, Resource.LIBRARY])
@pytest.mark.parametrize("ready", [False, True])
def test_obsolete_completion_preserves_new_controller_state(qtbot, tmp_path, resource, ready):
    host, controller, runner = setup_host(tmp_path)
    if resource is Resource.LIBRARY:
        runner.deliver(shared(tmp_path))
    controller.select_folder(tmp_path)
    now = datetime.now(timezone.utc)
    execution = ExecutionResult(uuid4(), RenamePlan(()).plan_id, now, now,
                                TransactionOutcome.SUCCEEDED, ())
    controller.record_execution_result(execution)
    if ready:
        controller.apply_naming_configuration(NamingConfigurationSnapshot(
            shared(tmp_path), library(tmp_path), controller.extraction_rules))
        plan = RenamePlan((RenamePlanItem(source_path=tmp_path / "a.opus",
            destination_path=tmp_path / "b.opus", metadata=None, status=RenameStatus.READY),))
        assert controller.accept_plan(plan, revision=controller.input_revision,
                                      naming_generation=controller.naming_generation)
        request = controller.begin_preflight()
        assert controller.finish_preflight(PreflightWorkerResult(
            request.task_id, request.revision, plan.plan_id,
            PreflightResult(plan.plan_id, now, ()))) is PreflightDisposition.READY
    else:
        controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new authoritative failure")
    before = dict(vars(controller))
    calls = len(runner.calls)
    result = runner.deliver(shared(tmp_path) if resource is Resource.BINDING else library(tmp_path))
    assert vars(controller) == before
    assert controller.undoable_execution is execution
    assert host.last_result is result and host.session.state.outcomes[-1] is result
    assert host.session.state.pending is None and host._request is None
    assert not host._recovery_timer.isActive()
    assert len(runner.calls) == calls
    assert not host.receive(result)
    assert vars(controller) == before
    if ready:
        assert controller.active_plan is plan and controller.latest_preflight is not None
        assert controller.cancel_preflight_confirmation(request.task_id)
    assert host.request_close()


@pytest.mark.parametrize("obsolete", [False, True])
@pytest.mark.parametrize("close", [False, True])
@pytest.mark.parametrize("failure", [False, True])
@pytest.mark.parametrize("resource", [Resource.BINDING, Resource.LIBRARY])
def test_current_and_obsolete_cancellation(qtbot, tmp_path, obsolete, close, failure, resource):
    current = [True]
    host, controller, runner = setup_host(tmp_path, owner_current=lambda: current[0])
    if resource is Resource.LIBRARY:
        runner.deliver(shared(tmp_path))
    calls = len(runner.calls)
    if close:
        assert not host.request_close()
    else:
        assert host.session.cancel()
    assert runner.calls[-1][1].is_set()
    if obsolete:
        current[0] = False
        controller.set_naming_readiness(NamingReadiness.BLOCKED, error="new authoritative failure")
    before = dict(vars(controller))
    observation = shared(tmp_path) if resource is Resource.BINDING else library(tmp_path)
    result = runner.deliver(code="cancelled_read") if failure else runner.deliver(observation)
    assert host.last_result is result and host.session.state.outcomes[-1] is result
    assert result.outcome is Outcome.READ_ONLY
    assert host.session.state.pending is None and len(runner.calls) == calls
    if obsolete:
        assert vars(controller) == before
    else:
        assert controller.naming_readiness is NamingReadiness.BLOCKED
        assert controller.naming_error == "startup_cancelled"
        controller.select_folder(tmp_path)
        assert controller.begin_scan() is None and controller.begin_preflight() is None
        assert controller.begin_execution(uuid4(), allow_warnings=False) is None
    assert host.request_close()


def test_foreign_and_duplicate_binding_result_preserve_successor(qtbot, tmp_path):
    host, controller, runner = setup_host(tmp_path)
    binding_result = runner.deliver(shared(tmp_path))
    request = runner.calls[-1][0]
    before = dict(vars(controller))
    session_before = host.session.state
    foreign = replace(request, operation_id=uuid4())
    assert not host.receive(StoreResult(foreign, Outcome.READ_ONLY, library(tmp_path)))
    assert not host.receive(binding_result)
    assert host.session.state == session_before and host.session.state.pending == request
    assert vars(controller) == before and host._request == request
    result = runner.deliver(library(tmp_path))
    before = dict(vars(controller))
    session_before = host.session.state
    assert not host.receive(binding_result) and not host.receive(result)
    assert vars(controller) == before and host.session.state == session_before
    assert len(runner.calls) == 2
    assert host.request_close()


def test_close_cancels_without_discarding_terminal(qtbot, tmp_path):
    host, controller, runner = setup_host(tmp_path)
    assert not host.request_close()
    assert runner.calls[0][1].is_set()
    result = runner.deliver(shared(tmp_path))
    assert result in host.session.state.outcomes
    assert len(runner.calls) == 1
    assert controller.naming_readiness is NamingReadiness.BLOCKED
    assert host.request_close()


def test_delivery_recovery_no_new_io(qtbot, tmp_path, monkeypatch):
    host, controller, runner = setup_host(tmp_path)
    request = runner.calls[0][0]
    result = StoreResult(request, Outcome.READ_ONLY, MissingNamingBinding(request.path))
    runner.last_result, runner.delivery_failure = result, "receiver failed"
    original = host.session.accept_result
    monkeypatch.setattr(host.session, "accept_result", lambda result: (_ for _ in ()).throw(RuntimeError("once")))
    host.recover_delivery()
    assert host.session.state.pending == request
    monkeypatch.setattr(host.session, "accept_result", original)
    host.recover_delivery()
    assert controller.naming_readiness is NamingReadiness.LEGACY_READY
    assert len(runner.calls) == 1
    assert host.request_close()


def test_submission_rejected_not_pending(qtbot, tmp_path):
    class Rejected(Runner):
        def submit(self, *args):
            raise SubmissionRejected("busy")
    controller = ApplicationController()
    host = NamingApplicationHost(controller, binding_path=tmp_path / "binding.json", runner=Rejected())
    host.start()
    assert controller.naming_readiness is NamingReadiness.BLOCKED
    assert host.request_close()


def test_window_guard_and_shared_handlers(qtbot, tmp_path, monkeypatch):
    controller = ApplicationController()
    window = MainWindow(controller, alias_settings=object(), title_cleanup_settings=object())
    qtbot.addWidget(window)
    runner = Runner()
    window.start_naming_startup(binding_path=tmp_path / "binding.json", runner=runner)
    window.show()
    assert not window.close()
    assert window.isVisible()
    assert runner.calls[0][1].is_set()
    runner.deliver(code="cancelled_read")
    assert window.close()
    # Separate ready Shared window: handlers must reject even direct invocation.
    second = MainWindow(ApplicationController(), alias_settings=object(), title_cleanup_settings=object())
    qtbot.addWidget(second)
    runner = Runner()
    second.start_naming_startup(binding_path=tmp_path / "binding.json", runner=runner)
    runner.deliver(shared(tmp_path))
    runner.deliver(library(tmp_path))
    def forbidden(*args):
        raise AssertionError("local editor opened")
    monkeypatch.setattr("music_renamer_gui.main_window.ArtistAliasDialog", forbidden)
    monkeypatch.setattr("music_renamer_gui.main_window.TitleCleanupDialog", forbidden)
    second._artist_aliases_requested()
    second._title_cleanup_requested()
    assert not second.alias_button.isEnabled()
    assert not second.title_cleanup_button.isEnabled()
    status = second.naming_status_label.text()
    assert "共享命名設定已就緒" in status
    assert "範本／藝人別名／標題清理" in status
    assert "管理範本與規則" in status and "明確保存 Library" in status
    assert "本機規則編輯器不可修改共享規則" in status
    second.close()


def test_native_persisted_restart_read_only(qtbot, tmp_path):
    store = NamingLibraryStore(tmp_path / "library.json")
    store.initialize(library(tmp_path).library)
    binding_store = NamingBindingStore(tmp_path / "binding.json")
    binding_store.save(shared(tmp_path).binding, binding_store.load())
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    for _ in range(2):
        host = NamingApplicationHost(ApplicationController(), binding_path=binding_store.path)
        host.start()
        qtbot.waitUntil(lambda: host.controller.naming_readiness is not NamingReadiness.PENDING, timeout=15000)
        assert host.controller.naming_readiness is NamingReadiness.SHARED_READY, (
            host.controller.naming_error, host.session.state.outcomes)
        assert host.controller.naming_configuration.binding.binding.selected_template_id == "custom.one"
        assert host.request_close()
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_background_heartbeat_and_main_thread_activation(qtbot, tmp_path):
    entered, release = Event(), Event()
    owner = get_ident()
    threads, activation, ticks = [], [], []
    class BindingStore:
        def __init__(self, path):
            pass
        def load(self):
            threads.append(get_ident())
            entered.set()
            assert release.wait(10)
            return shared(tmp_path)
    class LibraryStore:
        def __init__(self, path):
            pass
        def load(self):
            threads.append(get_ident())
            return library(tmp_path)
    class Controller(ApplicationController):
        def apply_naming_configuration(self, snapshot):
            activation.append(get_ident())
            return super().apply_naming_configuration(snapshot)
    host = NamingApplicationHost(Controller(), binding_path=tmp_path / "binding.json",
        runner=ThreadPoolStoreRunner(binding_factory=BindingStore, library_factory=LibraryStore))
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(True))
    timer.start(5)
    host.start()
    try:
        qtbot.waitUntil(lambda: entered.is_set() and bool(ticks))
    finally:
        release.set()
    qtbot.waitUntil(lambda: host.controller.naming_readiness is NamingReadiness.SHARED_READY, timeout=15000)
    timer.stop()
    assert all(thread != owner for thread in threads)
    assert activation == [owner]
    assert host.request_close()


def test_pending_loading_gates_and_undo_preserved(qtbot, tmp_path):
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    now = datetime.now(timezone.utc)
    execution = ExecutionResult(uuid4(), RenamePlan(()).plan_id, now, now,
                                TransactionOutcome.SUCCEEDED, ())
    controller.record_execution_result(execution)
    host, _, runner = setup_host(tmp_path, controller=controller)
    assert controller.begin_scan() is None
    assert controller.begin_preflight() is None
    assert controller.undoable_execution is execution
    assert controller.derive_ui_state().undo_enabled
    runner.deliver(code="io_error")
    assert controller.undoable_execution is execution
    assert controller.derive_ui_state().undo_enabled
    assert host.request_close()


def test_legacy_local_editor_handlers_unchanged(qtbot, tmp_path, monkeypatch):
    window = MainWindow(ApplicationController(), alias_settings=object(), title_cleanup_settings=object())
    qtbot.addWidget(window)
    runner = Runner()
    window.start_naming_startup(binding_path=tmp_path / "binding.json", runner=runner)
    runner.deliver(MissingNamingBinding(tmp_path / "binding.json"))
    calls = []
    class CancelDialog:
        def __init__(self, *args):
            calls.append(True)
        def exec(self):
            return 0
    monkeypatch.setattr("music_renamer_gui.main_window.ArtistAliasDialog", CancelDialog)
    monkeypatch.setattr("music_renamer_gui.main_window.TitleCleanupDialog", CancelDialog)
    window._artist_aliases_requested()
    window._title_cleanup_requested()
    assert calls == [True, True]
    assert window.alias_button.isEnabled() and window.title_cleanup_button.isEnabled()
    window.close()


def test_real_missing_load_no_artifacts(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "unused-appdata"))
    host = NamingApplicationHost(ApplicationController(), binding_path=tmp_path / "absent" / "binding.json")
    host.start()
    qtbot.waitUntil(lambda: host.controller.naming_readiness is not NamingReadiness.PENDING, timeout=15000)
    assert host.controller.naming_readiness is NamingReadiness.LEGACY_READY
    assert not list(tmp_path.iterdir())
    assert host.request_close()


@pytest.mark.parametrize("payload", ["{broken", '{"schema_version":99,"mode":"legacy_local","library_path":null,"selected_template_id":null}'])
def test_native_invalid_binding(qtbot, tmp_path, payload):
    path = tmp_path / "binding.json"
    path.write_text(payload, encoding="utf-8")
    before = path.read_bytes()
    host = NamingApplicationHost(ApplicationController(), binding_path=path)
    host.start()
    qtbot.waitUntil(lambda: host.controller.naming_readiness is not NamingReadiness.PENDING, timeout=15000)
    assert host.controller.naming_readiness is NamingReadiness.BLOCKED
    assert path.read_bytes() == before
    assert host.request_close()


def test_idle_host_and_window_lifetime(qtbot, tmp_path):
    window = MainWindow(ApplicationController())
    runner = Runner()
    window.start_naming_startup(binding_path=tmp_path / "binding.json", runner=runner)
    runner.deliver(MissingNamingBinding(tmp_path / "binding.json"))
    runner.calls.clear()  # Test harness must not retain delivered callbacks.
    window_reference, host_reference = ref(window), ref(window.naming_host)
    destroyed = []
    window.destroyed.connect(lambda: destroyed.append("window"))
    window.naming_host.destroyed.connect(lambda: destroyed.append("host"))
    window.close()
    del window
    assert window_reference() is None and host_reference() is None
    assert set(destroyed) == {"window", "host"}


@pytest.mark.parametrize("close_pending", [False, True])
def test_binding_terminal_before_worker_exit_handoff(qtbot, tmp_path, monkeypatch, close_pending):
    from music_renamer_gui import naming_store_runner as bridge
    release, returning, library_entered = Event(), Event(), Event()
    calls = []
    original_run = bridge._Runnable.run
    def held_run(worker):
        original_run(worker)
        if worker.request.resource is Resource.BINDING:
            returning.set()
            assert release.wait(10)
    monkeypatch.setattr(bridge._Runnable, "run", held_run)
    class BindingStore:
        def __init__(self, path):
            pass
        def load(self):
            calls.append("binding")
            return shared(tmp_path)
    class LibraryStore:
        def __init__(self, path):
            pass
        def load(self):
            library_entered.set()
            calls.append("library")
            return library(tmp_path)
    runner = ThreadPoolStoreRunner(binding_factory=BindingStore, library_factory=LibraryStore)
    host = NamingApplicationHost(ApplicationController(), binding_path=tmp_path / "binding.json", runner=runner)
    host.start()
    try:
        qtbot.waitUntil(lambda: returning.is_set() and host.session.state.pending.resource is Resource.LIBRARY)
        first = host.session.state.outcomes[0]
        second = host.session.state.pending
        assert first.request.operation_id != second.operation_id
        assert not library_entered.is_set()
        assert runner._pool.maxThreadCount() == 1
        runner._deliver(first)  # Old / duplicate terminal cannot clear the successor.
        assert host.session.state.pending == second and runner._active.request == second
        assert host.controller.naming_readiness is NamingReadiness.PENDING
        if close_pending:
            assert not host.request_close()
    finally:
        release.set()
    qtbot.waitUntil(lambda: host.session.state.pending is None, timeout=15000)
    assert len(host.session.state.outcomes) == 2
    if close_pending:
        assert host.controller.naming_readiness is NamingReadiness.BLOCKED
        assert host.last_result.failure.code == "cancelled_read"
        assert calls == ["binding"]
    else:
        assert host.controller.naming_readiness is NamingReadiness.SHARED_READY
        assert calls == ["binding", "library"]
    assert host.request_close()

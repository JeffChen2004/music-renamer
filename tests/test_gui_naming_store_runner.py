"""Qt bridge tests plus native Store IO in external, isolated NTFS directories."""

import hashlib
import os
import weakref
from dataclasses import replace
from threading import Event, get_ident

import pytest
from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from music_renamer_core.naming_library import NamingLibrary, NamingLibraryError, TemplateDefinition
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
    NamingLibraryStoreError,
)
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.naming_binding import (
    LoadedNamingBinding, MissingNamingBinding, NamingBinding, NamingBindingStore, NamingMode,
)
from music_renamer_gui.naming_session import (
    NamingSession, NamingSessionError, Operation, Outcome, Resource, StoreRequest, SubmissionRejected,
)
from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner, execute_store_request


def request(tmp_path, operation=Operation.LOAD, resource=Resource.LIBRARY, **kwargs):
    path = tmp_path / ("library.json" if resource is Resource.LIBRARY else "binding.json")
    return StoreRequest(resource, operation, path, 0, 0, **kwargs)


def confirmed(request):
    return LoadedNamingLibrary(NamingLibrary(), LibraryToken(request.path, 0, "0" * 64))


def wait_result(qtbot, session, action):
    req = action()
    qtbot.waitUntil(lambda: session.state.pending is None, timeout=15000)
    result = session.state.outcomes[-1]
    assert result.request == req
    return result


def make_session(tmp_path, **factories):
    runner = ThreadPoolStoreRunner(**factories)
    session = NamingSession(runner, binding_path=tmp_path / "binding.json")
    session.set_binding_draft(NamingBinding(NamingMode.SHARED, str(tmp_path / "library.json"), "builtin.music-renamer"))
    return session, runner


def test_worker_io_queued_delivery_and_ui_heartbeat(qtbot, tmp_path):
    entered, release = Event(), Event()
    worker_threads, received, heartbeat = [], [], []
    owner = get_ident()
    class BlockingStore:
        def __init__(self, path):
            self.path = path
        def load(self):
            worker_threads.append(get_ident())
            entered.set()
            if not release.wait(10):
                raise RuntimeError("Test barrier not released")
            return MissingNamingLibrary(self.path)
    runner = ThreadPoolStoreRunner(library_factory=BlockingStore)
    runner.submit(request(tmp_path), Event(), lambda value: received.append((value, QThread.currentThread())))
    try:
        qtbot.waitUntil(entered.is_set)
        QTimer.singleShot(0, lambda: heartbeat.append(get_ident()))
        qtbot.waitUntil(lambda: bool(heartbeat))
        assert heartbeat == [owner] and not received
        with pytest.raises(SubmissionRejected) as caught:
            runner.submit(request(tmp_path), Event(), received.append)
        assert caught.value.code == "busy"
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(received))
    assert worker_threads[0] != owner
    assert received[0][1] == QApplication.instance().thread()
    assert isinstance(received[0][0].observation, MissingNamingLibrary)
    runner._deliver(received[0][0])  # Duplicate queued completion is harmless.
    assert len(received) == 1


def test_pending_runner_lifetime_and_cancelled_read(qtbot, tmp_path):
    entered, release = Event(), Event()
    received, cancellation = [], Event()
    class Store:
        def __init__(self, path):
            self.path = path
        def load(self):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("No release")
            return MissingNamingLibrary(self.path)
    runner = ThreadPoolStoreRunner(library_factory=Store)
    ref = weakref.ref(runner)
    runner.submit(request(tmp_path), cancellation, received.append)
    del runner
    try:
        qtbot.waitUntil(entered.is_set)
        assert ref() is not None  # Pending ownership, not an idle global leak.
        cancellation.set()
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(received))
    assert received[0].outcome is Outcome.READ_ONLY
    assert received[0].failure.code == "cancelled_read"
    qtbot.waitUntil(lambda: ref() is None)


def test_callback_failure_retains_terminal_outcome_no_retry(qtbot, tmp_path):
    calls = []
    class Store:
        def __init__(self, path):
            self.path = path
        def initialize(self, candidate, **kwargs):
            calls.append(candidate)
            return LoadedNamingLibrary(candidate, LibraryToken(self.path, 0, "0" * 64))
    runner = ThreadPoolStoreRunner(library_factory=Store)
    def failed_callback(result):
        raise RuntimeError("Receiver failure")
    runner.submit(request(tmp_path, Operation.INITIALIZE, candidate=NamingLibrary()), Event(), failed_callback)
    qtbot.waitUntil(lambda: runner.delivery_failure is not None)
    assert runner.last_result.outcome is Outcome.COMMITTED
    assert runner.delivery_failure == "RuntimeError: Receiver failure" and len(calls) == 1


def test_qt_submission_rejection_releases_session_pending(qtbot, tmp_path, monkeypatch):
    session, runner = make_session(tmp_path)
    monkeypatch.setattr(runner._pool, "tryStart", lambda worker: False)
    session.load_library()
    assert session.state.pending is None
    assert session.state.outcomes[-1].failure.code == "submission_failed"
    assert runner._active is None


@pytest.mark.parametrize("cancel_successor", [False, True])
def test_terminal_write_bounded_successor_handoff(qtbot, tmp_path, monkeypatch, cancel_successor):
    from music_renamer_gui import naming_store_runner as bridge
    release, terminal_sent = Event(), Event()
    calls, received, heartbeat = [], [], []
    original_run = bridge._Runnable.run
    first = request(tmp_path, Operation.INITIALIZE, candidate=NamingLibrary())
    second = request(tmp_path, Operation.INITIALIZE, candidate=NamingLibrary())
    cancellation = Event()
    def held_run(worker):
        original_run(worker)
        if worker.request == first:
            terminal_sent.set()
            assert release.wait(10)
    monkeypatch.setattr(bridge._Runnable, "run", held_run)
    class Store:
        def __init__(self, path):
            self.path = path
        def initialize(self, candidate, **kwargs):
            calls.append(candidate)
            return LoadedNamingLibrary(candidate, LibraryToken(self.path, candidate.revision, "a" * 64))
    runner = ThreadPoolStoreRunner(library_factory=Store)
    def on_first(result):
        received.append(result)
        runner.submit(second, cancellation, received.append)
    timer = QTimer()
    timer.timeout.connect(lambda: heartbeat.append(True))
    timer.start(5)
    runner.submit(first, Event(), on_first)
    try:
        qtbot.waitUntil(lambda: terminal_sent.is_set() and bool(received) and bool(heartbeat))
        assert len(calls) == 1 and runner._active.request == second
        with pytest.raises(SubmissionRejected, match="busy"):
            runner.submit(request(tmp_path), Event(), received.append)
        runner._deliver(received[0])
        assert runner._active.request == second and len(received) == 1
        if cancel_successor:
            cancellation.set()
    finally:
        release.set()
    qtbot.waitUntil(lambda: len(received) == 2)
    timer.stop()
    assert received[0].outcome is Outcome.COMMITTED
    if cancel_successor:
        assert received[1].outcome is Outcome.NOT_COMMITTED
        assert received[1].failure.code == "cancelled_before_commit"
        assert len(calls) == 1
    else:
        assert received[1].outcome is Outcome.COMMITTED and len(calls) == 2
    assert runner._active is None


def test_pending_io_still_rejects_unrelated_submission(qtbot, tmp_path):
    entered, release = Event(), Event()
    results = []
    class Store:
        def __init__(self, path):
            self.path = path
        def load(self):
            entered.set()
            assert release.wait(10)
            return MissingNamingLibrary(self.path)
    runner = ThreadPoolStoreRunner(library_factory=Store)
    runner.submit(request(tmp_path), Event(), results.append)
    try:
        qtbot.waitUntil(entered.is_set)
        with pytest.raises(SubmissionRejected, match="busy"):
            runner.submit(request(tmp_path), Event(), results.append)
        assert results == []
    finally:
        release.set()
    qtbot.waitUntil(lambda: len(results) == 1)


def test_unexpected_runner_error_is_delivered_as_unknown(qtbot, tmp_path, monkeypatch):
    runner = ThreadPoolStoreRunner()
    def fail(*args):
        raise RuntimeError("Unexpected runner failure")
    monkeypatch.setattr(runner, "_execute", fail)
    received = []
    runner.submit(request(tmp_path, Operation.INITIALIZE, candidate=NamingLibrary()), Event(), received.append)
    qtbot.waitUntil(lambda: bool(received))
    assert received[0].outcome is Outcome.UNKNOWN
    assert received[0].failure.code == "unexpected_error"


def test_runner_requires_gui_thread(qtbot):
    from threading import Thread
    errors = []
    def construct():
        try:
            ThreadPoolStoreRunner()
        except RuntimeError as error:
            errors.append(str(error))
    thread = Thread(target=construct)
    thread.start()
    thread.join(5)
    assert not thread.is_alive() and errors == ["Store runner requires the GUI main thread"]


def test_dispatch_error_after_acceptance_keeps_ownership(qtbot, tmp_path, monkeypatch):
    entered, release = Event(), Event()
    class Store:
        def __init__(self, path):
            self.path = path
        def load(self):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("No release")
            return MissingNamingLibrary(self.path)
    session, runner = make_session(tmp_path, library_factory=Store)
    start = runner._pool.tryStart
    def accept_then_raise(worker):
        assert start(worker)
        assert entered.wait(5)
        raise RuntimeError("Ambiguous dispatch failure")
    monkeypatch.setattr(runner._pool, "tryStart", accept_then_raise)
    try:
        with pytest.raises(RuntimeError):
            session.load_library()
        assert session.state.pending is not None and session.state.cancellation_requested
        assert runner._active is not None
    finally:
        release.set()
    qtbot.waitUntil(lambda: session.state.pending is None)
    assert session.state.outcomes[-1].failure.code == "cancelled_read"


@pytest.mark.parametrize("code", ["stale_save", "lock_timeout", "cancelled_before_commit", "commit_outcome_unknown"])
def test_structured_store_errors_preserve_details(tmp_path, code):
    req = request(tmp_path, Operation.INITIALIZE, candidate=NamingLibrary())
    domain = NamingLibraryError("invalid_template", "Bad template", field="template", issues=("unknown_placeholder",))
    class Store:
        def __init__(self, path):
            pass
        def initialize(self, *args, **kwargs):
            raise NamingLibraryStoreError(code, "publish", req.path, cause=domain)
    result = execute_store_request(req, Event(), library_factory=Store)
    assert result.outcome is (Outcome.UNKNOWN if code == "commit_outcome_unknown" else Outcome.NOT_COMMITTED)
    assert result.failure.code == code and result.failure.operation == "publish"
    assert result.failure.details[1].code == "invalid_template"
    assert result.failure.details[1].field == "template"
    assert result.failure.details[1].issues == ("'unknown_placeholder'",)


@pytest.mark.parametrize("late_cancel", [False, True])
def test_write_outcome_not_replaced_by_late_cancellation(tmp_path, late_cancel):
    req = request(tmp_path, Operation.INITIALIZE, candidate=NamingLibrary())
    cancel = Event()
    class Store:
        def __init__(self, path):
            pass
        def initialize(self, *args, **kwargs):
            if late_cancel:
                cancel.set()
            return confirmed(req)
    result = execute_store_request(req, cancel, library_factory=Store)
    assert result.outcome is Outcome.COMMITTED and result.failure is None


def test_unexpected_write_exception_is_unknown_and_predispatch_cancel_has_no_io(tmp_path):
    req = request(tmp_path, Operation.INITIALIZE, candidate=NamingLibrary())
    calls = []
    class Store:
        def __init__(self, path):
            calls.append(path)
        def initialize(self, *args, **kwargs):
            raise RuntimeError("Maybe published")
    result = execute_store_request(req, Event(), library_factory=Store)
    assert result.outcome is Outcome.UNKNOWN and result.failure.code == "unexpected_error"
    cancel = Event()
    cancel.set()
    result = execute_store_request(req, cancel, library_factory=Store)
    assert result.outcome is Outcome.NOT_COMMITTED and result.failure.code == "cancelled_before_commit"
    assert calls == [req.path]


def test_close_harness_waits_without_blocking_or_changing_media_state(qtbot, tmp_path):
    entered, release = Event(), Event()
    class Store:
        def __init__(self, path):
            self.path = path
        def load(self):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("No release")
            return MissingNamingLibrary(self.path)
    session, runner = make_session(tmp_path, library_factory=Store)
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    media_request = controller.begin_scan()
    before = dict(vars(controller))
    class CloseHarness(QWidget):
        def closeEvent(self, event):
            if not session.request_close():
                event.ignore()
            else:
                super().closeEvent(event)
    window = CloseHarness()
    qtbot.addWidget(window)
    window.show()
    session.load_library()
    try:
        qtbot.waitUntil(entered.is_set)
        assert not window.close() and window.isVisible()
        assert session.state.pending and session.state.cancellation_requested
    finally:
        release.set()
    qtbot.waitUntil(lambda: session.state.pending is None)
    assert window.close()
    assert vars(controller) == before
    assert media_request.template_text == controller.template_text


@pytest.fixture
def native(tmp_path):
    if os.name != "nt":
        pytest.skip("Native Windows NTFS required")
    from pathlib import Path
    assert not tmp_path.resolve().is_relative_to(Path(__file__).resolve().parents[1])
    return tmp_path


def test_native_background_library_binding_and_hash(qtbot, native):
    session, runner = make_session(native)
    assert isinstance(wait_result(qtbot, session, session.load_library).observation, MissingNamingLibrary)
    assert not list(native.iterdir())
    session.set_library_draft(NamingLibrary())
    init = wait_result(qtbot, session, session.initialize_library)
    assert init.outcome is Outcome.COMMITTED and init.observation.token.revision == 0
    draft = init.observation.library.add_template(TemplateDefinition("custom.jp", "繁體中文・日本語", "【{artist}】 {title}"))
    session.set_library_draft(draft)
    saved = wait_result(qtbot, session, session.save_library)
    assert saved.observation.token.revision == 1
    assert saved.observation.token.sha256 == hashlib.sha256(saved.request.path.read_bytes()).hexdigest()
    assert NamingLibraryStore(saved.request.path).load() == saved.observation
    assert isinstance(wait_result(qtbot, session, session.load_binding).observation, MissingNamingBinding)
    binding = replace(session.state.binding_draft.binding, selected_template_id="custom.jp")
    session.discard_draft(Resource.BINDING)
    session.set_binding_draft(binding)
    bound = wait_result(qtbot, session, session.save_binding)
    assert isinstance(bound.observation, LoadedNamingBinding)
    assert bound.observation.token.sha256 == hashlib.sha256(session.binding_path.read_bytes()).hexdigest()
    assert NamingBindingStore(session.binding_path).load() == bound.observation
    assert session.resolve_template() == "【{artist}】 {title}"


@pytest.mark.parametrize("resource", [Resource.LIBRARY, Resource.BINDING])
def test_native_stale_conflict_preserves_draft(qtbot, native, resource):
    session, runner = make_session(native)
    wait_result(qtbot, session, session.load_library)
    session.set_library_draft(NamingLibrary())
    init = wait_result(qtbot, session, session.initialize_library).observation
    if resource is Resource.LIBRARY:
        NamingLibraryStore(init.token.path).save(init.library, init.token)
        before = session.state.library_draft
        result = wait_result(qtbot, session, session.save_library)
        assert result.failure.code == "stale_save" and session.state.library_draft is before
    else:
        wait_result(qtbot, session, session.load_binding)
        binding = session.state.binding_draft.binding
        session.discard_draft(Resource.BINDING)
        session.set_binding_draft(binding)
        bound = wait_result(qtbot, session, session.save_binding).observation
        NamingBindingStore(session.binding_path).save(NamingBinding(), bound.token)
        before = session.state.binding_draft
        result = wait_result(qtbot, session, session.save_binding)
        assert result.failure.code == "stale_binding" and session.state.binding_draft is before
    assert result.outcome is Outcome.NOT_COMMITTED and session.state.reconciliations


def test_native_postpublication_unknown_and_reconcile(qtbot, native, monkeypatch):
    session, runner = make_session(native)
    wait_result(qtbot, session, session.load_library)
    session.set_library_draft(NamingLibrary())
    wait_result(qtbot, session, session.initialize_library)
    before = session.state.library_draft
    # Fault injection retains the native publication; only verification fails.
    original = NamingLibraryStore._read
    def fail_verification(store, api, path):
        observed = original(store, api, path)
        if isinstance(observed, LoadedNamingLibrary) and observed.library.revision == 1:
            raise OSError("Injected postpublication verification failure")
        return observed
    with monkeypatch.context() as patch:
        patch.setattr(NamingLibraryStore, "_read", fail_verification)
        unknown = wait_result(qtbot, session, session.save_library)
    assert unknown.outcome is Outcome.UNKNOWN
    assert session.state.library_draft is before
    observed = wait_result(qtbot, session, lambda: session.reconcile(unknown.request.operation_id))
    assert observed.observation.token.revision == 1
    assert session.state.library_draft.base_token.revision == 0
    assert session.state.reconciliations[0].observed == observed.observation


def test_native_lock_timeout_and_cancel_with_real_owner(qtbot, native):
    # A separate thread owns a native lock; Events establish contention, no sleep.
    from threading import Thread
    session, runner = make_session(native)
    wait_result(qtbot, session, session.load_library)
    session.set_library_draft(NamingLibrary())
    initial = wait_result(qtbot, session, session.initialize_library).observation
    locked, release, failures = Event(), Event(), []
    def owner():
        try:
            store = NamingLibraryStore(initial.token.path)
            api = store._windows()
            with store._location(api) as path, store._lock(api, path, 5, None):
                locked.set()
                if not release.wait(15):
                    raise RuntimeError("Owner release missing")
        except Exception as error:
            failures.append(error)
    thread = Thread(target=owner)
    thread.start()
    try:
        qtbot.waitUntil(locked.is_set)
        timeout = wait_result(qtbot, session, lambda: session.save_library(timeout=0))
        assert timeout.failure.code == "lock_timeout"
        session.save_library(timeout=5)
        assert not session.request_close()
        qtbot.waitUntil(lambda: session.state.pending is None)
        assert session.state.outcomes[-1].failure.code == "cancelled_before_commit"
        assert initial.token.path.read_bytes()  # Still a valid original document.
        assert NamingLibraryStore(initial.token.path).load() == initial
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and not failures
    assert wait_result(qtbot, session, session.save_library).outcome is Outcome.COMMITTED

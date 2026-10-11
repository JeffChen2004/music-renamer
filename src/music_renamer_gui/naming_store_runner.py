"""Single-flight Qt bridge to the two official Stores; no media orchestration."""

from __future__ import annotations

from threading import Event
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication

from music_renamer_core.naming_library_store import NamingLibraryStore, NamingLibraryStoreError
from .naming_binding import NamingBindingError, NamingBindingStore
from .naming_session import (
    ErrorDetail, Operation, Outcome, Resource, StoreFailure, StoreRequest, StoreResult,
    SubmissionRejected,
)


def _failure(error: Exception, request: StoreRequest) -> StoreFailure:
    details = []
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        details.append(ErrorDetail(type(current).__name__, str(current), getattr(current, "code", None),
                                   getattr(current, "field", None),
                                   tuple(repr(issue) for issue in getattr(current, "issues", ()))))
        current = getattr(current, "cause", None) or current.__cause__
    return StoreFailure(getattr(error, "code", "unexpected_error"),
                        getattr(error, "operation", request.operation.value),
                        getattr(error, "path", None) or request.path, tuple(details))


def execute_store_request(request: StoreRequest, cancellation: Event, *,
                          library_factory=NamingLibraryStore,
                          binding_factory=NamingBindingStore) -> StoreResult:
    """Called off the UI thread. Factory injection is a focused test seam.

    Read cancellation cannot interrupt native IO. After write dispatch, only
    the Store's terminal result determines commitment; never test Event again
    to turn confirmed publication into a false cancellation.
    """
    read = request.operation is Operation.LOAD
    try:
        if cancellation.is_set():
            code = "cancelled_read" if read else "cancelled_before_commit"
            return StoreResult(request, Outcome.READ_ONLY if read else Outcome.NOT_COMMITTED,
                               failure=StoreFailure(code, request.operation.value, request.path))
        factory = library_factory if request.resource is Resource.LIBRARY else binding_factory
        store = factory(request.path)
        if read:
            observation = store.load()
            if cancellation.is_set():
                return StoreResult(request, Outcome.READ_ONLY,
                                   failure=StoreFailure("cancelled_read", "load", request.path))
        elif request.operation is Operation.INITIALIZE:
            observation = store.initialize(request.candidate, timeout=request.timeout, cancel=cancellation.is_set)
        else:
            observation = store.save(request.candidate, request.expected,
                                     timeout=request.timeout, cancel=cancellation.is_set)
        return StoreResult(request, Outcome.READ_ONLY if read else Outcome.COMMITTED, observation)
    except (NamingLibraryStoreError, NamingBindingError) as error:
        outcome = (Outcome.READ_ONLY if read else Outcome.UNKNOWN
                   if error.code == "commit_outcome_unknown" else Outcome.NOT_COMMITTED)
        return StoreResult(request, outcome, failure=_failure(error, request))
    except Exception as error:
        # Unknown exceptions cannot establish a writer's pre-publication state.
        return StoreResult(request, Outcome.READ_ONLY if read else Outcome.UNKNOWN,
                           failure=_failure(error, request))


class _Signals(QObject):
    finished = Signal(object)


class _Runnable(QRunnable):
    def __init__(self, request: StoreRequest, cancellation: Event, execute: Callable) -> None:
        super().__init__()
        self.request, self.cancellation, self.execute = request, cancellation, execute
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.execute(self.request, self.cancellation)
        except Exception as error:
            # Also cover unexpected runner errors outside the Store adapter.
            outcome = Outcome.READ_ONLY if self.request.operation is Operation.LOAD else Outcome.UNKNOWN
            result = StoreResult(self.request, outcome, failure=_failure(error, self.request))
        self.signals.finished.emit(result)


# Retain a pending runner even if a future caller accidentally drops its reference.
# No idle runner retention or persistent operation history.
_LIVE_RUNNERS: set[ThreadPoolStoreRunner] = set()


class ThreadPoolStoreRunner(QObject):
    """Construct/use on QApplication's thread; retain owner until terminal delivery.

    Never parent to a short-lived dialog. Close policy must keep the application
    event loop alive; thread termination and synchronous wait are not provided.
    """

    def __init__(self, *, library_factory=NamingLibraryStore, binding_factory=NamingBindingStore) -> None:
        app = QApplication.instance()
        if app is None or QThread.currentThread() != app.thread():
            raise RuntimeError("Store runner requires the GUI main thread")
        super().__init__()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._library_factory, self._binding_factory = library_factory, binding_factory
        self._active: _Runnable | None = None
        self._callback: Callable | None = None
        self._handoff_available = False
        self.last_result: StoreResult | None = None
        self.delivery_failure: str | None = None

    def submit(self, request: StoreRequest, cancellation: Event,
               on_result: Callable[[StoreResult], object]) -> None:
        if QThread.currentThread() != self.thread():
            raise SubmissionRejected("wrong_thread")
        if self._active is not None:
            raise SubmissionRejected("busy")
        try:
            if not isinstance(request, StoreRequest) or not isinstance(cancellation, Event) or not callable(on_result):
                raise TypeError("Invalid submission")
            worker = _Runnable(request, cancellation, self._execute)
            worker.signals.finished.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        except Exception as error:
            raise SubmissionRejected("submission_failed") from error
        handoff = self._handoff_available
        self._handoff_available = False
        self._active, self._callback = worker, on_result
        _LIVE_RUNNERS.add(self)
        try:
            accepted = self._pool.tryStart(worker)
            if not accepted and handoff:
                # Store IO has ended, but the previous run() may still be returning.
                # The private one-thread pool starts this successor only after that
                # runnable exits. _active bounds the queue to ONE owned successor;
                # unrelated submissions remain busy until its terminal delivery.
                self._pool.start(worker)
                accepted = True
        except Exception as error:
            # An unexpected dispatch exception is not proof that Qt rejected work.
            # Keep owner/cancellation/result delivery alive rather than claim no IO.
            cancellation.set()
            raise RuntimeError("Store dispatch acceptance is unknown") from error
        if not accepted:
            self._active, self._callback = None, None
            _LIVE_RUNNERS.discard(self)
            raise SubmissionRejected("submission_failed")

    def _execute(self, request: StoreRequest, cancellation: Event) -> StoreResult:
        return execute_store_request(request, cancellation, library_factory=self._library_factory,
                                     binding_factory=self._binding_factory)

    @Slot(object)
    def _deliver(self, result: StoreResult) -> None:
        if self._active is None or result.request != self._active.request:
            return
        self.last_result = result
        self.delivery_failure = None
        callback = self._callback
        self._active, self._callback = None, None
        self._handoff_available = True
        try:
            callback(result)
        except Exception as error:
            # Terminal persistence result remains queryable for explicit recovery.
            # A callback exception is NOT a Store write failure or retry signal.
            self.delivery_failure = f"{type(error).__name__}: {error}"
        finally:
            if self._active is None:
                _LIVE_RUNNERS.discard(self)

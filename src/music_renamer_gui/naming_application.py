"""Application-owned, read-only startup bridge; no migration or Store writer."""

from __future__ import annotations

from pathlib import Path
from weakref import ref

from PySide6.QtCore import QObject, QTimer, Signal

from music_renamer_core.naming_library_store import LoadedNamingLibrary
from .controller import (
    ApplicationController, BusyTask, NamingConfigurationSnapshot, NamingReadiness,
)
from .naming_binding import LoadedNamingBinding, MissingNamingBinding, NamingMode
from .naming_session import NamingSession, NamingSessionError, Resource
from .naming_store_runner import ThreadPoolStoreRunner


class _StartupRunner:
    def __init__(self, host):
        self.host = ref(host)

    def submit(self, request, cancellation, callback):
        host = self.host()
        if host is None:
            raise NamingSessionError("owner_unavailable")
        host._request = request
        host._controller_generation = host.controller.naming_generation
        host.runner.submit(request, cancellation, host.receive)


class NamingApplicationHost(QObject):
    """Keep this owner and its window alive until terminal delivery.

    Construction performs no IO. start() dispatches only Binding/Library LOADs.
    The Session's Binding draft is only a resource cursor, never activation data.
    """

    changed = Signal()

    def __init__(self, controller: ApplicationController, *, binding_path: Path,
                 runner=None, owner_current=None):
        super().__init__()
        self.controller = controller
        self.runner = runner if runner is not None else ThreadPoolStoreRunner()
        self.session = NamingSession(_StartupRunner(self), binding_path=binding_path)
        self._owner_current = owner_current or (lambda: True)
        self._request = None
        self._controller_generation = None
        self._started = False
        self._closing = False
        self.last_result = None
        self.delivery_failure = None
        self._recovery_timer = QTimer(self)
        self._recovery_timer.setInterval(50)
        self._recovery_timer.timeout.connect(self.recover_delivery)

    def start(self):
        if self._started:
            raise NamingSessionError("startup_already_started")
        self._started = True
        self.controller.set_naming_readiness(NamingReadiness.PENDING)
        self._recovery_timer.start()
        self.changed.emit()
        try:
            self.session.load_binding()
            # SubmissionRejected is handled synchronously by Session itself.
            self._submission_terminal()
        except Exception as error:
            self.block(str(error))

    def block(self, message):
        self.controller.set_naming_readiness(NamingReadiness.BLOCKED, error=message)
        if self.session.state.pending is None:
            self._recovery_timer.stop()
        self.changed.emit()

    def _submission_terminal(self):
        if self.session.state.pending is None and self.session.state.outcomes:
            result = self.session.state.outcomes[-1]
            if result.request == self._request and result != self.last_result:
                self.last_result = result
                self.block(result.failure.code if result.failure else "startup_unavailable")

    def receive(self, result):
        state = self.session.state
        if state.pending != result.request or result.request != self._request:
            return False
        request = result.request
        current = (
            self._owner_current()
            and request.binding_generation == state.binding_generation
            and request.draft_generation == state.draft_generation
            and request.path == (self.session.binding_path if request.resource is Resource.BINDING
                                 else state.library_path)
            and self._controller_generation == self.controller.naming_generation
        )
        cancelled = self._closing or state.cancellation_requested
        # Record the real terminal outcome even when activation is now obsolete.
        if not self.session.accept_result(result):
            return False
        self.last_result = result
        self._request = None
        self.delivery_failure = None
        if not current:
            self._recovery_timer.stop()
            self.changed.emit()
            return True
        if cancelled:
            self.block("startup_cancelled")
            return True
        if result.failure is not None:
            self.block(result.failure.code)
            return True
        if self.controller.busy_task is not BusyTask.NONE:
            self.block("media_busy")
            return True
        try:
            if request.resource is Resource.BINDING:
                binding = self.session.state.binding
                if isinstance(binding, MissingNamingBinding) or (
                    isinstance(binding, LoadedNamingBinding)
                    and binding.binding.mode is NamingMode.LEGACY_LOCAL
                ):
                    self.controller.set_naming_readiness(NamingReadiness.LEGACY_READY)
                    self._recovery_timer.stop()
                elif isinstance(binding, LoadedNamingBinding):
                    self.session.set_binding_draft(binding.binding)
                    self.session.load_library()
                    self._submission_terminal()
                else:
                    self.block("binding_unavailable")
            else:
                binding, library = self.session.state.binding, self.session.state.library
                if not isinstance(binding, LoadedNamingBinding) or not isinstance(library, LoadedNamingLibrary):
                    self.block("library_missing")
                else:
                    self.controller.apply_naming_configuration(NamingConfigurationSnapshot(
                        binding, library, self.controller.extraction_rules))
                    self._recovery_timer.stop()
        except Exception as error:
            self.block(getattr(error, "code", str(error)))
        self.changed.emit()
        return True

    def recover_delivery(self):
        """Re-deliver an existing terminal result, never repeat Store IO."""
        if not getattr(self.runner, "delivery_failure", None):
            return
        result = getattr(self.runner, "last_result", None)
        if result is None or result.request != self.session.state.pending:
            return
        self.delivery_failure = self.runner.delivery_failure
        try:
            self.receive(result)
        except Exception as error:
            self.delivery_failure = str(error)
            self.changed.emit()

    def request_close(self):
        self._closing = True
        permitted = self.session.request_close()
        if not permitted:
            self.changed.emit()
        else:
            self._recovery_timer.stop()
        return permitted

    @property
    def status_text(self):
        state = self.controller.naming_readiness
        if self.delivery_failure:
            return "命名設定結果交付失敗；保留操作並等待復原：" + self.delivery_failure
        return {
            NamingReadiness.PENDING: "正在載入命名設定…",
            NamingReadiness.LEGACY_READY: "本機命名設定已就緒",
            NamingReadiness.SHARED_READY: "共享命名設定已就緒（藝人別名／標題清理唯讀）",
            NamingReadiness.BLOCKED: "命名設定無法使用：" + (self.controller.naming_error or ""),
        }[state]

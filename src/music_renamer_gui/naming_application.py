"""Application-owned startup and explicit selection; official background Stores."""

from __future__ import annotations

from pathlib import Path
from dataclasses import dataclass, replace
from enum import Enum
from threading import get_ident
from uuid import UUID, uuid4
from weakref import ref

from PySide6.QtCore import QObject, QTimer, Signal
from shiboken6 import isValid

from music_renamer_core.naming_library_store import LoadedNamingLibrary
from .controller import (
    ApplicationController, BusyTask, NamingConfigurationSnapshot, NamingReadiness,
)
from .naming_binding import LoadedNamingBinding, MissingNamingBinding, NamingBinding, NamingMode
from .naming_session import (
    NamingSession, NamingSessionError, Operation, Outcome, Reconciliation, Resource,
    StoreFailure, StoreRequest, StoreResult,
)
from .naming_store_runner import ThreadPoolStoreRunner


class SelectionPhase(Enum):
    SAVING = "saving"
    RELOADING_LIBRARY = "reloading_library"
    READING_BINDING = "reading_binding"
    REVIEW_READY = "review_ready"
    ACTIVATED = "activated"
    BLOCKED = "blocked"
    OBSOLETE = "obsolete"


@dataclass(frozen=True, slots=True)
class _SelectionIntent:
    identity: UUID
    candidate_id: str
    library_path: Path
    generation: int
    revision: int
    phase: SelectionPhase
    review_only: bool = False
    committed_save: StoreResult | None = None
    failure: StoreFailure | None = None


@dataclass(frozen=True, slots=True)
class SelectionObservation:
    """Derived immutable view; persisted/active values are not draft values."""

    intent_id: UUID | None
    persisted_selected_id: str | None
    candidate_id: str | None
    active_selected_id: str | None
    phase: SelectionPhase | None
    pending: StoreRequest | None
    failure: StoreFailure | None
    committed_save: StoreResult | None
    unresolved: tuple[Reconciliation, ...]


class _StartupRunner:
    def __init__(self, host):
        self.host = ref(host)

    def submit(self, request, cancellation, callback):
        host = self.host()
        if host is None:
            raise NamingSessionError("owner_unavailable")
        host._request = request
        host._request_intent = host._selection.identity if host._selection else None
        if host._selection is None:
            host._controller_generation = host.controller.naming_generation
        host.runner.submit(request, cancellation, host.receive)


class NamingApplicationHost(QObject):
    """Keep this owner and its window alive until terminal delivery.

    Construction performs no IO. start() dispatches only Binding/Library LOADs.
    Selection writes require an explicit Host API call; no production UI calls it.
    The Session's Binding draft is only a resource cursor, never activation data.
    """

    changed = Signal()

    def __init__(self, controller: ApplicationController, *, binding_path: Path,
                 runner=None, owner_current=None):
        super().__init__()
        self._owner_thread = get_ident()
        self.controller = controller
        self.runner = runner if runner is not None else ThreadPoolStoreRunner()
        self.session = NamingSession(_StartupRunner(self), binding_path=binding_path)
        self._owner_current = owner_current or (lambda: True)
        self._request = None
        self._controller_generation = None
        self._selection = None
        self._request_intent = None
        self._admitting = False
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
                if self._selection is not None:
                    self.last_result = result
                    self._request = None
                    self._finish_selection_result(result,
                        self._request_current(result.request, self.session.state), self._closing)
                    return
                self.last_result = result
                self.block(result.failure.code if result.failure else "startup_unavailable")

    def receive(self, result):
        state = self.session.state
        if state.pending != result.request or result.request != self._request:
            return False
        request = result.request
        selection = self._selection
        if selection is not None and self._request_intent != selection.identity:
            return False
        current = self._request_current(request, state)
        cancelled = self._closing or state.cancellation_requested
        # Record the real terminal outcome even when activation is now obsolete.
        if not self.session.accept_result(result):
            return False
        self.last_result = result
        self._request = None
        self.delivery_failure = None
        if selection is not None:
            self._finish_selection_result(result, current, cancelled)
            return True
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

    def _request_current(self, request, state):
        return (
            self._owner_current()
            and request.binding_generation == state.binding_generation
            and request.draft_generation == state.draft_generation
            and request.path == (self.session.binding_path if request.resource is Resource.BINDING
                                 else state.library_path)
            and (self._intent_current() if self._selection is not None else
                 self._controller_generation == self.controller.naming_generation)
        )

    @property
    def selection_owner_available(self) -> bool:
        """Read-only owner admission hint, not a template/source validation grant."""
        return (isValid(self) and get_ident() == self._owner_thread
                and not self._closing and not self._admitting and self._owner_current())

    @property
    def selection_observation(self) -> SelectionObservation:
        state, intent = self.session.state, self._selection
        binding = state.binding
        active = self.controller.naming_configuration
        return SelectionObservation(
            intent.identity if intent else None,
            binding.binding.selected_template_id if isinstance(binding, LoadedNamingBinding) else None,
            intent.candidate_id if intent else None,
            active.binding.binding.selected_template_id if active else None,
            intent.phase if intent else None, state.pending, intent.failure if intent else None,
            intent.committed_save if intent else None, state.reconciliations)

    def _selection_idle(self):
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        if self._closing or not self._owner_current():
            raise NamingSessionError("owner_unavailable")
        if self._admitting or self.session.state.pending is not None:
            raise NamingSessionError("busy")
        if self.controller.busy_task is not BusyTask.NONE:
            raise NamingSessionError("media_busy")
        active = self.controller.naming_configuration
        if active is None:
            raise NamingSessionError("shared_configuration_required")
        if self.controller.template_text != active.validated_values()[0]:
            raise NamingSessionError("dirty_working_text")
        return active

    def request_template_selection(self, template_id: str) -> UUID:
        """Clean working text only; no UI consent or mode switching is implied."""
        active = self._selection_idle()
        state = self.session.state
        if state.reconciliations:
            raise NamingSessionError("reconciliation_required")
        if self.controller.naming_readiness is not NamingReadiness.SHARED_READY:
            raise NamingSessionError("shared_not_ready")
        if state.binding != active.binding or state.library != active.library:
            raise NamingSessionError("source_not_active")
        candidate = NamingBinding(NamingMode.SHARED, active.binding.binding.library_path, template_id)
        active.library.library.resolve_template(candidate.selected_template_id)
        draft = state.binding_draft
        if draft is not None and (draft.binding != state.binding.binding or draft.base != state.binding):
            raise NamingSessionError("binding_draft_unresolved")
        # All preconditions above are non-mutating. A clean cursor may be rebuilt
        # from the confirmed base; unresolved candidates are never silently rebased.
        self.session.discard_draft(Resource.BINDING)
        self.session.set_binding_draft(candidate)
        self._begin_selection(template_id, active.library.token.path, SelectionPhase.SAVING)
        self._dispatch_selection(self.session.save_binding)
        return self._selection.identity

    def _begin_selection(self, candidate_id, path, phase, *, review_only=False, committed_save=None):
        self.controller.set_naming_readiness(NamingReadiness.PENDING)
        self._selection = _SelectionIntent(uuid4(), candidate_id, path,
            self.controller.naming_generation, self.controller.input_revision, phase,
            review_only, committed_save)

    def _intent_current(self):
        intent = self._selection
        return (intent is not None and self._owner_current()
                and intent.generation == self.controller.naming_generation
                and intent.revision == self.controller.input_revision)

    def _dispatch_selection(self, action):
        intent = self._selection
        state = self.session.state
        generations = (state.binding_generation, state.draft_generation)
        previous_admission = self._admitting
        self._admitting = True
        try:
            # Own admission before notifying synchronous Qt callers. There is
            # not yet a Session request/Event, so close must stop dispatch here.
            self.changed.emit()
            state = self.session.state
            if (self._selection.identity != intent.identity or not self._intent_current()
                    or generations != (state.binding_generation, state.draft_generation)):
                if self._selection.identity == intent.identity:
                    self._selection = replace(self._selection, phase=SelectionPhase.OBSOLETE)
                    self._recovery_timer.stop()
                    self.changed.emit()
                return
            if self._closing or self.controller.busy_task is not BusyTask.NONE:
                self._selection_failure(StoreFailure(
                    "selection_cancelled" if self._closing else "media_busy",
                    "dispatch", self.session.binding_path))
                return
            self._recovery_timer.start()
            action()
            self._submission_terminal()
        except Exception as error:
            if self.session.state.pending is not None:
                # Ambiguous dispatch retains ownership until real terminal delivery.
                self.delivery_failure = str(error)
                self.changed.emit()
            else:
                self._selection_failure(StoreFailure(getattr(error, "code", "unexpected_error"),
                    "dispatch", self.session.binding_path))
        finally:
            # Session pending owns accepted submissions from here. Rejected or
            # cancelled admission leaves no permanent Host busy reservation.
            self._admitting = previous_admission

    def _selection_failure(self, failure):
        self._selection = replace(self._selection, phase=SelectionPhase.BLOCKED, failure=failure)
        code = ("selection_saved_activation_unavailable" if self._selection.committed_save
                else failure.code)
        self.block(code)

    def _finish_selection_result(self, result, current, cancelled):
        intent = self._selection
        request = result.request
        if request.operation is Operation.SAVE and result.outcome is Outcome.COMMITTED:
            self._selection = replace(intent, committed_save=result)
        if not current:
            self._selection = replace(self._selection, phase=SelectionPhase.OBSOLETE)
            self._recovery_timer.stop()
            self.changed.emit()
            return
        if cancelled or result.failure is not None:
            self._selection_failure(result.failure or StoreFailure(
                "selection_cancelled", request.operation.value, request.path))
            return
        if self.controller.busy_task is not BusyTask.NONE:
            self._selection_failure(StoreFailure("media_busy", "activate", request.path))
            return
        try:
            if request.resource is Resource.BINDING:
                binding = self.session.state.binding
                if (not isinstance(binding, LoadedNamingBinding)
                        or binding.binding.mode is not NamingMode.SHARED
                        or Path(binding.binding.library_path) != intent.library_path):
                    raise NamingSessionError("shared_binding_source_mismatch")
                if request.operation is Operation.SAVE:
                    if (result.outcome is not Outcome.COMMITTED
                            or binding.binding.selected_template_id != intent.candidate_id):
                        raise NamingSessionError("selection_commit_mismatch")
                elif not intent.review_only:
                    raise NamingSessionError("unexpected_selection_operation")
                # During review keep the original candidate/base. Binding path is
                # fixed in this slice, so no draft rebase is needed for Library LOAD.
                self._selection = replace(self._selection, phase=SelectionPhase.RELOADING_LIBRARY)
                self._dispatch_selection(self.session.load_library)
            else:
                snapshot = self._selection_snapshot()
                self._recovery_timer.stop()
                if intent.review_only:
                    self._selection = replace(self._selection, phase=SelectionPhase.REVIEW_READY)
                else:
                    self.controller.apply_naming_configuration(snapshot)
                    self._selection = replace(self._selection, phase=SelectionPhase.ACTIVATED)
                self.changed.emit()
        except Exception as error:
            self._selection_failure(StoreFailure(getattr(error, "code", "invalid_configuration"),
                "activate", request.path))

    def _selection_snapshot(self):
        state = self.session.state
        if (not isinstance(state.binding, LoadedNamingBinding)
                or not isinstance(state.library, LoadedNamingLibrary)
                or state.library.token.path != self._selection.library_path):
            raise NamingSessionError("selection_sources_unavailable")
        return NamingConfigurationSnapshot(state.binding, state.library, self.controller.extraction_rules)

    def reload_selection_sources(self) -> UUID:
        """Explicit read-only review; does not adopt, acknowledge, rebase or Save."""
        active = self._selection_idle()
        if self.session.state.library_path != active.library.token.path:
            raise NamingSessionError("shared_binding_source_mismatch")
        previous = self._selection
        requirements = self.session.state.reconciliations
        if any(x.result.request.resource is not Resource.BINDING for x in requirements):
            raise NamingSessionError("unexpected_reconciliation_resource")
        self._begin_selection(previous.candidate_id if previous else
            active.binding.binding.selected_template_id, active.library.token.path,
            SelectionPhase.READING_BINDING, review_only=True,
            committed_save=previous.committed_save if previous else None)
        self._dispatch_selection(lambda: self.session.reconcile(requirements[0].result.request.operation_id)
            if requirements else self.session.load_binding())
        return self._selection.identity

    def adopt_selection_sources(self, intent_id: UUID) -> None:
        """Explicitly adopt reviewed current values, not proof of an unknown Save."""
        self._selection_idle()
        intent, state = self._selection, self.session.state
        if (intent is None or intent.identity != intent_id or not self._intent_current()
                or intent.phase is not SelectionPhase.REVIEW_READY
                or self.last_result is None
                or self.last_result.request.binding_generation != state.binding_generation
                or self.last_result.request.draft_generation != state.draft_generation):
            raise NamingSessionError("selection_review_required")
        snapshot = self._selection_snapshot()
        for requirement in state.reconciliations:
            if requirement.observed != state.binding:
                raise NamingSessionError("reload_required")
        self.controller.apply_naming_configuration(snapshot)
        for requirement in state.reconciliations:
            self.session.acknowledge_reconciliation(requirement.result.request.operation_id)
        self.session.discard_draft(Resource.BINDING)
        self.session.set_binding_draft(state.binding.binding)
        self._selection = replace(intent, phase=SelectionPhase.ACTIVATED)
        self.changed.emit()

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
        was_closing = self._closing
        self._closing = True
        permitted = self.session.request_close() and not self._admitting
        if not permitted:
            if not was_closing and not self._admitting:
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

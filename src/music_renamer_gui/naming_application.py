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

from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
)
from .controller import (
    ApplicationController, BusyTask, NamingConfigurationSnapshot, NamingReadiness,
)
from .naming_binding import LoadedNamingBinding, MissingNamingBinding, NamingBinding, NamingMode
from .naming_session import (
    LibraryDraft, NamingSession, NamingSessionError, Operation, Outcome, Reconciliation, Resource,
    StoreFailure, StoreRequest, StoreResult,
)
from .naming_store_runner import ThreadPoolStoreRunner
from .naming_close import NamingClosePreflight
from .template_manager import ManagerTerminalNotice, TemplateManagerHost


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
    manager_notice: ManagerTerminalNotice | None = None
    manager_checkpoint: tuple[StoreResult, LibraryToken] | None = None
    connection: _ConnectionSource | None = None
    connection_request: StoreRequest | None = None
    review_id: UUID | None = None
    review_result: StoreResult | None = None
    review_binding: LoadedNamingBinding | None = None


@dataclass(frozen=True, slots=True)
class _ManagerSource:
    owner_id: UUID
    manager: object  # weak reference; the caller owns the Manager lifetime
    generation: int
    binding: LoadedNamingBinding
    path: Path
    previous_operations: frozenset[UUID]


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


@dataclass(frozen=True, slots=True)
class _CandidateIntent:
    identity: UUID
    owner_id: UUID
    session_id: int
    controller_id: int
    binding: LoadedNamingBinding | MissingNamingBinding
    binding_generation: int
    draft_generation: int
    revision: int
    generation: int
    path: Path
    phase: str = "waiting"
    request: StoreRequest | None = None
    result: StoreResult | None = None


@dataclass(frozen=True, slots=True)
class CandidateLibraryPreview:
    """Read-only point-in-time projection, never an activation/selection grant.

    Ask the Host again before using it; retained projections are not live leases.
    No Template ID is implicitly selected, including the Library default.
    """
    intent_id: UUID
    owner_id: UUID
    session_id: int
    binding: LoadedNamingBinding | MissingNamingBinding
    path: Path
    phase: str
    operation_id: UUID | None
    result: StoreResult | None
    loaded: LoadedNamingLibrary | None
    templates: tuple[TemplateDefinition, ...]
    failure: StoreFailure | None
    eligible: bool


@dataclass(frozen=True, slots=True)
class _ConnectionSource:
    owner_id: UUID
    session_id: int
    controller_id: int
    preview_id: UUID
    preview_result: StoreResult
    binding: LoadedNamingBinding | MissingNamingBinding


class InitializationPhase(Enum):
    INITIALIZING = "initializing"
    HANDOFF = "handoff"
    LOADING_CANDIDATE = "loading_candidate"
    READY = "ready"
    BLOCKED = "blocked"
    CREATED_INCOMPLETE = "created_but_handoff_incomplete"


@dataclass(frozen=True, slots=True)
class _InitializationIntent:
    identity: UUID
    source: _CandidateIntent
    draft_generation: int
    phase: InitializationPhase = InitializationPhase.INITIALIZING
    draft: LibraryDraft | None = None
    request: StoreRequest | None = None
    result: StoreResult | None = None
    candidate_id: UUID | None = None
    cancelled: bool = False
    failure: StoreFailure | None = None


@dataclass(frozen=True, slots=True)
class InitializationObservation:
    """Creation evidence, separate from a fresh Preview or connection grant."""
    initialization_id: UUID
    path: Path
    phase: InitializationPhase
    request: StoreRequest | None
    result: StoreResult | None
    candidate_id: UUID | None
    failure: StoreFailure | None
    cancelled: bool


@dataclass(frozen=True, slots=True)
class ConnectionObservation:
    """Persisted connection and reviewed source, never an Adoption grant."""
    connection_id: UUID
    path: Path
    selected_id: str
    phase: SelectionPhase
    persisted_binding: LoadedNamingBinding | MissingNamingBinding | None
    committed_save: StoreResult | None
    review_id: UUID | None
    review_result: StoreResult | None
    review_library: LoadedNamingLibrary | None
    token_changed: bool
    requires_confirmation: bool
    failure: StoreFailure | None
    pending: StoreRequest | None
    unresolved: tuple[Reconciliation, ...]


class _StartupRunner:
    def __init__(self, host):
        self.host = ref(host)

    def submit(self, request, cancellation, callback):
        host = self.host()
        if host is None:
            raise NamingSessionError("owner_unavailable")
        host._request = request
        initialization = host._initialization
        if (request.operation is Operation.INITIALIZE and initialization is not None
                and initialization.phase is InitializationPhase.INITIALIZING
                and initialization.request is None and host._admitting
                and host.session.state.library_draft is initialization.draft
                and request.path == initialization.source.path):
            host._initialization = replace(initialization, request=request)
        if host._selection is not None and host._selection.connection is not None:
            host._selection = replace(host._selection, connection_request=request)
        if host._candidate_dispatching:
            host._candidate = replace(host._candidate, request=request, phase="loading",
                                     draft_generation=request.draft_generation)
            host._candidate_request = request
            host._candidate_request_id = host._candidate.identity
        host._request_intent = host._selection.identity if host._selection else None
        if host._selection is None:
            host._controller_generation = host.controller.naming_generation
        host.runner.submit(request, cancellation, host.receive)


class NamingApplicationHost(QObject):
    """Keep this owner and its window alive until terminal delivery.

    Construction performs no IO. start() dispatches only Binding/Library LOADs.
    Selection writes require an explicit Host API call. Binding drafts/candidate
    read cursors are never persisted observations or activation data.
    """

    changed = Signal()

    def __init__(self, controller: ApplicationController, *, binding_path: Path,
                 runner=None, owner_current=None):
        super().__init__()
        self._owner_thread = get_ident()
        self.owner_id = uuid4()
        self._manager_source = None
        self._reviewed_operations = set()
        self.controller = controller
        self.runner = runner if runner is not None else ThreadPoolStoreRunner()
        self.session = NamingSession(_StartupRunner(self), binding_path=binding_path)
        self._owner_current = owner_current or (lambda: True)
        self._request = None
        self._controller_generation = None
        self._selection = None
        self._request_intent = None
        self._admitting = False
        self._cancelled_admission = None
        self._started = False
        self._startup_completed = False
        self._candidate = None
        self._candidate_request = None
        self._candidate_request_id = None
        self._candidate_dispatching = False
        self._initialization = None
        self._closing = False
        self._close_reservation = None
        self.last_result = None
        self.delivery_failure = None
        self._recovery_timer = QTimer(self)
        self._recovery_timer.setInterval(50)
        self._recovery_timer.timeout.connect(self.recover_delivery)

    def start(self):
        if self._close_reservation is not None:
            raise NamingSessionError("busy")
        if self._closing:
            raise NamingSessionError("owner_unavailable")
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
                if self._initialization is not None and result.request == self._initialization.request:
                    self._finish_initialization(result, accepted=True)
                    return
                if result.request == self._candidate_request:
                    self._finish_candidate_result(result, self.session.state.cancellation_requested)
                    return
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
        if self._initialization is not None and result.request == self._initialization.request:
            self._finish_initialization(result)
            return True
        if result.request == self._candidate_request:
            cancelled = state.cancellation_requested
            if not self.session.accept_result(result):
                return False
            self._finish_candidate_result(result, cancelled)
            return True
        request = result.request
        selection = self._selection
        if selection is not None and self._request_intent != selection.identity:
            return False
        session, controller = self.session, self.controller
        current = self._request_current(request, state)
        # Ownership predicates can synchronously request cancellation. Capture
        # it after the callback, before accept_result clears the pending flag.
        latest = session.state
        cancelled = self._closing or latest.cancellation_requested
        if selection is not None and selection.connection is not None:
            current = (current and self.session is session and self.controller is controller
                and self._connection_current(selection) and self._request == request
                and self._request_intent == selection.identity and latest.pending == request
                and request.binding_generation == latest.binding_generation
                and request.draft_generation == latest.draft_generation)
        # Record the real terminal outcome even when activation is now obsolete.
        if not session.accept_result(result):
            return False
        if (self.session is not session or self._selection is not selection and (
                selection is None or self._selection is None
                or self._selection.identity != selection.identity)):
            return True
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
                    self._startup_completed = True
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
        intent = self._selection
        if intent is not None and intent.connection is not None:
            current = self._owner_current()
            return (current and self._connection_current(intent)
                and request == intent.connection_request
                and request.binding_generation == self.session.state.binding_generation
                and request.draft_generation == self.session.state.draft_generation
                and request.path == (self.session.binding_path if request.resource is Resource.BINDING
                                     else intent.library_path))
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
                and self._close_reservation is None and not self._closing and not self._admitting
                and self._owner_current() and self._close_reservation is None
                and not self._closing and not self._admitting)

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

    def _source_idle(self, *, candidate_pending=False):
        """Source-neutral lifecycle guards; no Shared configuration requirement."""
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        controller, session, state = self.controller, self.session, self.session.state
        inputs = (controller.input_revision, controller.naming_generation)
        if self._close_reservation is not None:
            raise NamingSessionError("busy")
        if self._closing or not self._owner_current() or self._closing:
            raise NamingSessionError("owner_unavailable")
        if (not isValid(self) or self.controller is not controller or self.session is not session
                or session.state is not state
                or inputs != (controller.input_revision, controller.naming_generation)):
            raise NamingSessionError("owner_unavailable")
        if (self._close_reservation is not None or self._admitting
                or state.pending is not None and not (
                    candidate_pending and state.pending == self._candidate_request)):
            raise NamingSessionError("busy")
        if controller.busy_task is not BusyTask.NONE:
            raise NamingSessionError("media_busy")

    def _selection_idle(self, *, allow_dirty=False):
        self._source_idle()
        active = self.controller.naming_configuration
        if active is None:
            raise NamingSessionError("shared_configuration_required")
        if not allow_dirty and self.controller.template_text != active.validated_values()[0]:
            raise NamingSessionError("dirty_working_text")
        return active

    def _candidate_source_current(self, intent):
        """Callback-free local checks, also used after external ownership code."""
        state, controller = self.session.state, self.controller
        return (isValid(self) and get_ident() == self._owner_thread
            and self._candidate is intent and intent.owner_id == self.owner_id
            and intent.session_id == id(self.session) and intent.controller_id == id(controller)
            and not self._closing and self._close_reservation is None
            and self._startup_completed and controller.naming_configuration is None
            and controller.naming_readiness is NamingReadiness.LEGACY_READY
            and controller.busy_task is BusyTask.NONE
            and intent.revision == controller.input_revision
            and intent.generation == controller.naming_generation
            and state.binding is intent.binding
            and state.binding_generation == intent.binding_generation
            and state.draft_generation == intent.draft_generation
            and state.binding_draft is None and state.library_draft is None
            and not state.reconciliations and intent.phase != "obsolete")

    def request_candidate_preview(self, path: str | Path) -> UUID:
        """Explicit Legacy/Missing -> candidate LOAD only; never writes/activates.

        One latest replacement may wait for the owned cancelled read's terminal
        delivery. No concurrent IO or unbounded queue is introduced.
        """
        return self._request_candidate_preview(path)

    def _request_candidate_preview(self, path, *, initialization=None):
        if initialization is None and self._initialization is not None and self._initialization.phase in (
                InitializationPhase.INITIALIZING, InitializationPhase.HANDOFF,
                InitializationPhase.LOADING_CANDIDATE):
            raise NamingSessionError("busy")
        self._source_idle(candidate_pending=True)
        if initialization is not None and not self._initialization_current(initialization):
            raise NamingSessionError("initialization_obsolete")
        state, controller = self.session.state, self.controller
        binding = state.binding
        if (not self._startup_completed or controller.naming_configuration is not None
                or controller.naming_readiness is not NamingReadiness.LEGACY_READY
                or not (isinstance(binding, MissingNamingBinding) or
                    isinstance(binding, LoadedNamingBinding)
                    and binding.binding.mode is NamingMode.LEGACY_LOCAL)):
            raise NamingSessionError("legacy_observation_required")
        if state.reconciliations:
            raise NamingSessionError("reconciliation_required")
        if state.binding_draft is not None or state.library_draft is not None:
            raise NamingSessionError("draft_present")
        if not isinstance(path, (str, Path)):
            raise TypeError("Expected explicit candidate path")
        admitted = NamingLibraryStore(path).path  # pure official spelling admission
        intent = _CandidateIntent(uuid4(), self.owner_id, id(self.session), id(controller),
            binding, state.binding_generation, state.draft_generation,
            controller.input_revision, controller.naming_generation, admitted)
        self._candidate = intent
        if initialization is not None:
            self._initialization = replace(initialization, candidate_id=intent.identity,
                phase=InitializationPhase.LOADING_CANDIDATE)
        if state.pending is not None:
            self._admitting = True
            try:
                self.session.cancel()  # retain the old request's terminal ownership
                self.changed.emit()
            finally:
                self._admitting = False
        else:
            self._dispatch_candidate()
        return intent.identity

    def _dispatch_candidate(self):
        intent = self._candidate
        previous_admission = self._admitting
        self._admitting = True
        try:
            self.changed.emit()
            current = self._owner_current()
            if (not current or not self._candidate_source_current(intent)
                    or self.session.state.pending is not None
                    or self._cancelled_admission == intent.identity):
                if self._candidate is intent:
                    self._candidate = replace(intent, phase="obsolete")
                return
            self._candidate_dispatching = True
            self._recovery_timer.start()
            self.session.load_library_candidate(intent.path)
            self._submission_terminal()
        except Exception:
            # Ambiguous submission retains Session/Runner ownership. The normal
            # delivery recovery still processes that request, without retrying IO.
            if self.session.state.pending is not None:
                self.session.cancel()
            else:
                if self._candidate is not None:
                    self._candidate = replace(self._candidate, phase="obsolete")
            raise
        finally:
            self._candidate_dispatching = False
            self._admitting = previous_admission
            if self._cancelled_admission == intent.identity:
                self._cancelled_admission = None
            if isValid(self) and self.session.state.pending is None:
                self._recovery_timer.stop()
            if isValid(self):
                self.changed.emit()

    def _finish_candidate_result(self, result, cancelled):
        request_id = self._candidate_request_id
        self.last_result = result
        self._request = self._candidate_request = self._candidate_request_id = None
        self.delivery_failure = None
        self._recovery_timer.stop()
        intent = self._candidate
        if intent is not None and intent.identity == request_id:
            try:
                current = self._owner_current()
            except Exception:
                # Keep real terminal evidence even if ownership validation raises.
                if self._candidate is intent:
                    self._candidate = replace(intent, result=result, phase="obsolete")
                self._finish_initialization_candidate(result, request_id)
                raise
            # The external callback may replace intent/owner or accept Close.
            valid = (current and self._candidate_source_current(intent)
                     and not cancelled and result.request == intent.request)
            if self._candidate is intent:
                self._candidate = replace(intent, result=result,
                    phase=("failed" if result.failure else "ready") if valid else "obsolete")
        elif intent is not None and intent.phase == "waiting":
            # The old outcome is retained above. Only the latest explicit intent
            # may dispatch, using its ORIGINAL controller/binding checkpoint.
            self._dispatch_candidate()
        self._finish_initialization_candidate(result, request_id)
        if isValid(self):
            self.changed.emit()

    def _finish_initialization_candidate(self, result, request_id):
        initialization = self._initialization
        if initialization is not None and initialization.candidate_id == request_id:
            ready = (self._candidate is not None and self._candidate.identity == request_id
                and self._candidate.phase == "ready" and not initialization.cancelled
                and isinstance(result.observation, LoadedNamingLibrary))
            self._initialization = replace(initialization,
                phase=InitializationPhase.READY if ready else InitializationPhase.CREATED_INCOMPLETE,
                failure=result.failure)

    def cancel_candidate_preview(self) -> None:
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        if self._candidate is not None:
            self._candidate = replace(self._candidate, phase="obsolete")
        if self._candidate_request is not None:
            self.session.cancel()

    @property
    def candidate_preview(self) -> CandidateLibraryPreview | None:
        intent = self._candidate
        if intent is None:
            return None
        current = get_ident() == self._owner_thread and isValid(self) and self._owner_current()
        result = intent.result
        value = result.observation if result is not None else None
        loaded = value if isinstance(value, LoadedNamingLibrary) else None
        state = self.session.state
        eligible = bool(current and self._candidate_source_current(intent)
            and not self._admitting and state.pending is None and intent.phase == "ready"
            and result is not None and state.outcomes and state.outcomes[-1] is result
            and result.request == intent.request and result.observation is state.library
            and state.library_path == intent.path and loaded is not None)
        return CandidateLibraryPreview(intent.identity, intent.owner_id, intent.session_id,
            intent.binding, intent.path, intent.phase,
            intent.request.operation_id if intent.request else None, result, loaded,
            loaded.library.available_templates if loaded else (),
            result.failure if result else None, eligible)

    @property
    def initialization_observation(self) -> InitializationObservation | None:
        intent = self._initialization
        if intent is None:
            return None
        return InitializationObservation(intent.identity, intent.source.path, intent.phase,
            intent.request, intent.result, intent.candidate_id, intent.failure, intent.cancelled)

    def _initialization_current(self, intent):
        """Original checkpoint only. No ownership callbacks or generation rebasing."""
        source, state, controller = intent.source, self.session.state, self.controller
        return (isValid(self) and get_ident() == self._owner_thread
            and self._initialization is intent and not intent.cancelled
            and source.owner_id == self.owner_id and source.session_id == id(self.session)
            and source.controller_id == id(controller) and self._candidate is source
            and not self._closing and self._close_reservation is None
            and self._startup_completed and controller.naming_configuration is None
            and controller.naming_readiness is NamingReadiness.LEGACY_READY
            and controller.busy_task is BusyTask.NONE
            and controller.input_revision == source.revision
            and controller.naming_generation == source.generation
            and state.binding is source.binding
            and state.binding_generation == source.binding_generation
            and state.draft_generation == intent.draft_generation
            and state.binding_draft is None and not state.reconciliations
            and self._cancelled_admission != intent.identity)

    def request_library_initialization(self, missing_preview_id: UUID, *,
                                       confirm_initialize: bool) -> UUID | None:
        """Explicit no-replace creation, never Binding persistence or activation."""
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        if type(confirm_initialize) is not bool:
            raise TypeError("confirm_initialize must be bool")
        if not confirm_initialize:
            return None
        if not isinstance(missing_preview_id, UUID):
            raise NamingSessionError("missing_preview_required")
        if self._admitting or self.session.state.pending is not None:
            raise NamingSessionError("busy")
        source, state = self._candidate, self.session.state
        if (source is None or source.identity != missing_preview_id
                or not self._candidate_source_current(source) or source.phase != "ready"
                or source.result is None or not isinstance(source.result.observation, MissingNamingLibrary)
                or source.result.observation is not state.library
                or source.result.request != source.request or not state.outcomes
                or state.outcomes[-1] is not source.result or state.library_path != source.path
                or self._initialization is not None and self._initialization.source.identity == source.identity):
            raise NamingSessionError("missing_preview_required")
        intent = _InitializationIntent(uuid4(), source, state.draft_generation)
        self._initialization = intent
        self._admitting = True
        try:
            self.changed.emit()
            current = self._owner_current()
            if (not current or not self._initialization_current(intent)
                    or self.session.state is not state):
                raise NamingSessionError("initialization_obsolete")
            self.session.set_library_draft(NamingLibrary())
            intent = replace(intent, draft=self.session.state.library_draft,
                draft_generation=self.session.state.draft_generation)
            self._initialization = intent
            self._recovery_timer.start()
            self.session.initialize_library()
            self._submission_terminal()
        except Exception:
            # Ambiguous submission stays owned until real terminal delivery.
            current = self._initialization
            if current is not None and current.identity == intent.identity:
                if self.session.state.pending == current.request and current.request is not None:
                    self.session.cancel()
                self._initialization = replace(current, cancelled=True,
                    phase=(InitializationPhase.CREATED_INCOMPLETE if current.result is not None
                           and current.result.outcome is Outcome.COMMITTED else InitializationPhase.BLOCKED))
            raise
        finally:
            self._admitting = False
            if self._cancelled_admission == intent.identity:
                self._cancelled_admission = None
            if isValid(self):
                if self.session.state.pending is None:
                    self._recovery_timer.stop()
                self.changed.emit()
        self._handoff_initialization()
        return intent.identity

    def _finish_initialization(self, result, *, accepted=False):
        intent, session = self._initialization, self.session
        error = None
        try:
            owned = bool(self._owner_current())
        except Exception as caught:
            owned, error = False, caught
        # Cancellation must be read after the last external callback and before
        # Session.accept_result clears it. Terminal truth is recorded regardless.
        state = session.state
        cancelled = state.cancellation_requested or self._closing
        current = (owned and self._initialization_current(intent)
            and state.library_draft is intent.draft
            and self._request == result.request and intent.request == result.request)
        if not accepted and not session.accept_result(result):
            return
        if self._request == result.request:
            self._request = None
        latest = self._initialization
        if latest is not None and latest.identity == intent.identity:
            committed = result.outcome is Outcome.COMMITTED
            draft = session.state.library_draft
            clean = (committed and isinstance(result.observation, LoadedNamingLibrary)
                and session.state.library is result.observation and draft is not None
                and draft.library is result.observation.library
                and draft.base_token == result.observation.token and draft.path == intent.source.path)
            self._initialization = replace(latest, result=result, draft=draft if clean else latest.draft,
                cancelled=latest.cancelled or cancelled,
                phase=(InitializationPhase.HANDOFF if current and clean and not cancelled else
                       InitializationPhase.CREATED_INCOMPLETE if committed else InitializationPhase.BLOCKED),
                failure=result.failure)
            self.last_result = result
            self.delivery_failure = None
        if isValid(self):
            if self.session is session and session.state.pending is None:
                self._recovery_timer.stop()
            self.changed.emit()
        if error is not None:
            raise error
        if not self._admitting:
            self._handoff_initialization()

    def _handoff_initialization(self):
        intent = self._initialization
        if intent is None or intent.phase is not InitializationPhase.HANDOFF:
            return
        state = self.session.state
        if (not self._initialization_current(intent) or self._admitting
                or state.pending is not None or state.library_draft is not intent.draft
                or not state.outcomes or state.outcomes[-1] is not intent.result
                or state.library is not intent.result.observation):
            self._initialization = replace(intent, phase=InitializationPhase.CREATED_INCOMPLETE)
            return
        # Only our exact clean committed draft can be discarded. No callback
        # occurs between this check, public discard, and checkpoint advancement.
        self.session.discard_draft(Resource.LIBRARY)
        intent = replace(intent, draft=None, draft_generation=self.session.state.draft_generation)
        self._initialization = intent
        try:
            # The identical public Candidate pipeline; attach the child identity
            # before its synchronous notifications, never synthesize a Preview.
            self._request_candidate_preview(intent.source.path, initialization=intent)
        finally:
            current = self._initialization
            if current is not None and current.identity == intent.identity:
                candidate = self._candidate
                if (current.phase is InitializationPhase.HANDOFF or candidate is None
                        or candidate.identity != current.candidate_id or candidate.phase == "obsolete"):
                    self._initialization = replace(current, phase=InitializationPhase.CREATED_INCOMPLETE)

    def cancel_library_initialization(self, initialization_id: UUID) -> None:
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        intent = self._initialization
        if intent is None or intent.identity != initialization_id:
            raise NamingSessionError("initialization_required")
        self._initialization = replace(intent, cancelled=True,
            phase=(InitializationPhase.CREATED_INCOMPLETE if intent.result is not None
                   and intent.result.outcome is Outcome.COMMITTED else InitializationPhase.BLOCKED))
        if self._admitting and intent.request is None:
            self._cancelled_admission = intent.identity
        pending = self.session.state.pending
        if pending is not None and (pending == intent.request or (
                self._candidate_request_id == intent.candidate_id and intent.candidate_id is not None
                and pending == self._candidate_request)):
            self.session.cancel()
        if intent.candidate_id is not None and self._candidate is not None and self._candidate.identity == intent.candidate_id:
            self._candidate = replace(self._candidate, phase="obsolete")

    def _connection_current(self, intent):
        """Callback-free ownership; no requirement for an old Shared snapshot."""
        source = intent.connection
        return (source is not None and isValid(self) and get_ident() == self._owner_thread
            and self._selection is intent and source.owner_id == self.owner_id
            and source.session_id == id(self.session) and source.controller_id == id(self.controller)
            and not self._closing and self._close_reservation is None
            and intent.phase is not SelectionPhase.OBSOLETE
            and self.controller.naming_configuration is None
            and self.controller.busy_task is BusyTask.NONE
            and intent.revision == self.controller.input_revision
            and intent.generation == self.controller.naming_generation
            and self.controller.naming_readiness in (NamingReadiness.PENDING, NamingReadiness.BLOCKED))

    def request_library_connection(self, preview_id: UUID, template_id: str) -> UUID:
        """Explicit consent to persist this connection (including next startup).

        Current-session Adoption is deliberately NOT provided by this API.
        Only this Host's current accepted Preview can supply the source.
        """
        self._source_idle()
        candidate, state = self._candidate, self.session.state
        controller, session = self.controller, self.session
        preview = self.candidate_preview  # external ownership predicate may reenter
        if (candidate is None or preview is None or preview.intent_id != preview_id
                or not preview.eligible or preview.loaded is None):
            raise NamingSessionError("candidate_preview_required")
        path = preview.loaded.token.path
        binding = NamingBinding(NamingMode.SHARED, str(path), template_id)
        preview.loaded.library.resolve_template(binding.selected_template_id)
        source = _ConnectionSource(self.owner_id, id(session), id(controller),
            candidate.identity, candidate.result, candidate.binding)
        # Everything after the last external callback is local validation/state
        # mutation until the guarded dispatch notification. Never recapture a
        # newer input generation as authority for this original confirmation.
        if (self.controller is not controller or self.session is not session
                or session.state is not state or self._admitting
                or not self._candidate_source_current(candidate)
                or state.pending is not None or candidate.result is not preview.result
                or not state.outcomes or state.outcomes[-1] is not candidate.result
                or state.library is not preview.loaded or preview.path != path
                or state.binding is not source.binding):
            raise NamingSessionError("candidate_preview_required")
        self._admitting = True
        try:
            controller.set_naming_readiness(NamingReadiness.PENDING)
            session.set_binding_draft(binding)
            self._selection = _SelectionIntent(uuid4(), template_id, path,
                controller.naming_generation, controller.input_revision, SelectionPhase.SAVING,
                review_only=True, connection=source)
            identity = self._selection.identity
            self._dispatch_selection(session.save_binding)
            return identity
        finally:
            self._admitting = False

    def reload_connection_sources(self, connection_id: UUID) -> UUID:
        """Read/reconcile the same connection only; no Save, rebase or adoption."""
        self._source_idle()
        intent, state = self._selection, self.session.state
        if (intent is None or intent.identity != connection_id or not self._connection_current(intent)
                or state.library_draft is not None):
            raise NamingSessionError("connection_review_required")
        requirements = state.reconciliations
        if any(x.result.request.resource is not Resource.BINDING for x in requirements):
            raise NamingSessionError("unexpected_reconciliation_resource")
        # No callbacks between this owned gate transition and intent checkpoint.
        self.controller.set_naming_readiness(NamingReadiness.PENDING)
        self._selection = replace(intent, generation=self.controller.naming_generation,
            phase=SelectionPhase.READING_BINDING, failure=None, review_id=None,
            review_result=None, review_binding=None)
        self._dispatch_selection(lambda: self.session.reconcile(requirements[0].result.request.operation_id)
            if requirements else self.session.load_binding())
        return connection_id

    @property
    def connection_observation(self) -> ConnectionObservation | None:
        intent = self._selection
        if intent is None or intent.connection is None:
            return None
        owned = get_ident() == self._owner_thread and isValid(self) and self._owner_current()
        state, result = self.session.state, intent.review_result
        current = (owned and self._connection_current(intent) and not self._admitting
            and state.pending is None and intent.phase is SelectionPhase.REVIEW_READY
            and result is not None and state.outcomes and state.outcomes[-1] is result
            and result.request.resource is Resource.LIBRARY and result.request.operation is Operation.LOAD
            and result.request == intent.connection_request
            and result.request.binding_generation == state.binding_generation
            and result.request.draft_generation == state.draft_generation
            and result.observation is state.library and state.binding is intent.review_binding
            and state.library_path == intent.library_path)
        reviewed = state.library if current and isinstance(state.library, LoadedNamingLibrary) else None
        original = intent.connection.preview_result.observation
        changed = (result is not None and isinstance(result.observation, LoadedNamingLibrary)
                   and result.observation.token != original.token)
        persisted = state.binding if isinstance(state.binding, (LoadedNamingBinding, MissingNamingBinding)) else None
        active = self.controller.naming_configuration
        adopted = (intent.phase is SelectionPhase.ACTIVATED and active is not None
                   and active.binding is intent.review_binding and result is not None
                   and active.library is result.observation)
        return ConnectionObservation(intent.identity, intent.library_path, intent.candidate_id,
            intent.phase, persisted, intent.committed_save, intent.review_id, result, reviewed,
            changed, not adopted, intent.failure, state.pending, state.reconciliations)

    def _connection_review_current(self, intent, review_id, state):
        """Callback-free first-Adoption authority, not a projection/Preview grant."""
        if (intent is None or not self._connection_current(intent)
                or self.session.state is not state or state.pending is not None
                or state.cancellation_requested or state.reconciliations
                or self._cancelled_admission == intent.identity
                or intent.phase is not SelectionPhase.REVIEW_READY or intent.review_id != review_id):
            return False
        saved, result, binding = intent.committed_save, intent.review_result, state.binding
        if (saved is None or saved.outcome is not Outcome.COMMITTED
                or saved.request.resource is not Resource.BINDING or saved.request.operation is not Operation.SAVE
                or saved.request.path != self.session.binding_path
                or not isinstance(saved.observation, LoadedNamingBinding)
                or not isinstance(binding, LoadedNamingBinding) or binding is not intent.review_binding
                or binding.token != saved.observation.token or binding.binding != saved.observation.binding
                or binding.binding.mode is not NamingMode.SHARED
                or binding.binding.selected_template_id != intent.candidate_id
                or Path(binding.binding.library_path) != intent.library_path
                or result is None or self.last_result is not result
                or not state.outcomes or state.outcomes[-1] is not result
                or result.outcome is not Outcome.READ_ONLY or result.failure is not None
                or result.request is not intent.connection_request
                or result.request.resource is not Resource.LIBRARY or result.request.operation is not Operation.LOAD
                or result.request.path != intent.library_path
                or result.request.binding_generation != state.binding_generation
                or result.request.draft_generation != state.draft_generation
                or not isinstance(state.library, LoadedNamingLibrary)
                or result.observation is not state.library or state.library.token.path != intent.library_path
                or state.library_path != intent.library_path):
            return False
        return True

    def adopt_library_connection(self, review_id: UUID, *, confirm_replace_working_configuration: bool) -> None:
        """Explicitly replace working Template/Alias/Cleanup; no persistence IO.

        False means Later: retain working inputs and the still-current Review.
        This API cannot obtain consent on the caller's behalf. Extraction stays
        app-local; the already saved Binding is never rolled back here.
        """
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        if type(confirm_replace_working_configuration) is not bool:
            raise TypeError("Expected explicit replacement consent")
        if not isinstance(review_id, UUID):
            raise NamingSessionError("connection_review_required")
        if not isValid(self) or self._closing:
            raise NamingSessionError("owner_unavailable")
        if self._admitting or self._close_reservation is not None:
            raise NamingSessionError("busy")
        if not confirm_replace_working_configuration:
            return
        controller, session, intent, state = self.controller, self.session, self._selection, self.session.state
        if not self._connection_review_current(intent, review_id, state):
            raise NamingSessionError("connection_review_required")
        self._admitting = True
        try:
            # Reserve admission before arbitrary ownership code: nested Adoption
            # is busy and coordinated Close can cancel this admission, not seal it.
            if not self._owner_current():
                raise NamingSessionError("owner_unavailable")
            snapshot = NamingConfigurationSnapshot(state.binding, state.library, controller.extraction_rules)
            # The last ownership callback has returned. Only local identity /
            # immutable source checks and the official activation follow.
            if (self.controller is not controller or self.session is not session
                    or not self._connection_review_current(intent, review_id, state)):
                raise NamingSessionError("connection_review_required")
            controller.apply_naming_configuration(snapshot)
            self._selection = replace(intent, phase=SelectionPhase.ACTIVATED)
        finally:
            self._admitting = False
            if self._cancelled_admission == intent.identity:
                self._cancelled_admission = None
        self.changed.emit()

    def cancel_library_connection(self, connection_id: UUID) -> None:
        """Invalidate progress; a pending write still owns its real terminal result."""
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        intent = self._selection
        if intent is None or intent.connection is None or intent.identity != connection_id:
            raise NamingSessionError("connection_review_required")
        self._selection = replace(intent, phase=SelectionPhase.OBSOLETE)
        if self.session.state.pending is not None:
            self.session.cancel()

    def register_template_manager(self, manager: TemplateManagerHost) -> None:
        """Explicit current-source link, no IO, signal connection or activation.

        Register an idle Manager before its next write. Source-generation changes
        invalidate this link; ordinary working-text edits do not. Past outcomes
        cannot be retroactively authorized by registering a different context.
        """
        state, active = self.session.state, self.controller.naming_configuration
        if not self.selection_owner_available or state.pending is not None:
            raise NamingSessionError("owner_unavailable")
        if (active is None or self.controller.naming_readiness is not NamingReadiness.SHARED_READY
                or state.binding != active.binding or state.library != active.library
                or state.reconciliations):
            raise NamingSessionError("shared_not_ready")
        if (not isinstance(manager, TemplateManagerHost) or not isValid(manager)
                or not manager.terminal_owner_available
                or manager.session.state.library_path != active.library.token.path):
            raise NamingSessionError("manager_source_mismatch")
        self._manager_source = _ManagerSource(manager.owner_id, ref(manager),
            self.controller.naming_generation, state.binding, active.library.token.path,
            frozenset(x.operation_id for x in manager.terminal_notices))

    def review_committed_library_change(self, notice: ManagerTerminalNotice) -> UUID:
        """Library-only review of a registered accepted Save, dirty text allowed.

        Never uses notice payload as activation data, writes Binding, or adopts.
        This is not an UNKNOWN reconciliation/repair or mode-switching API.
        """
        source, state = self._manager_source, self.session.state
        if not self.selection_owner_available or state.pending is not None:
            raise NamingSessionError("owner_unavailable")
        if source is None or not isinstance(notice, ManagerTerminalNotice):
            raise NamingSessionError("manager_notice_untrusted")
        manager = source.manager()
        if (manager is None or not isValid(manager) or notice.owner_id != source.owner_id
                or not manager.owns_terminal_notice(notice)
                or notice.operation_id in source.previous_operations
                or notice.operation_id in self._reviewed_operations):
            raise NamingSessionError("manager_notice_untrusted")
        active = self.controller.naming_configuration
        continuing_review = (self._selection is not None and self._selection.review_only
            and self._selection.manager_notice is not None and self._intent_current()
            and self.controller.naming_readiness is NamingReadiness.PENDING)
        if (active is None or (self.controller.naming_readiness is not NamingReadiness.SHARED_READY
                              and not continuing_review)
                or source.generation != self.controller.naming_generation
                or state.binding != source.binding or active.binding != source.binding
                or state.library_path != source.path or notice.path != source.path
                or state.reconciliations):
            raise NamingSessionError("manager_context_obsolete")
        if notice.operation is not Operation.SAVE or not notice.confirmed_committed:
            raise NamingSessionError("manager_commit_required")
        manager_state = manager.session.state
        if (not manager.terminal_owner_available or manager_state.reconciliations
                or not isinstance(manager_state.library, LoadedNamingLibrary)):
            raise NamingSessionError("manager_observation_required")
        checkpoint = (manager_state.outcomes[-1], manager_state.library.token)
        self._reviewed_operations.add(notice.operation_id)
        self._begin_selection(source.binding.binding.selected_template_id, source.path,
                              SelectionPhase.RELOADING_LIBRARY, review_only=True)
        # Advance only for the gate transition this method itself owns, never for
        # an external/newer generation observed by a late callback.
        self._manager_source = replace(source, generation=self.controller.naming_generation)
        self._selection = replace(self._selection, manager_notice=notice, manager_checkpoint=checkpoint)
        self._dispatch_selection(self.session.load_library)
        return self._selection.identity

    def manager_notice_current(self, notice: ManagerTerminalNotice) -> bool:
        """Readonly source ownership for GUI failure presentation, not adoption."""
        if not self.selection_owner_available:
            return False
        source, active, state = self._manager_source, self.controller.naming_configuration, self.session.state
        manager = source.manager() if source is not None else None
        return (source is not None and active is not None and manager is not None and isValid(manager)
                and isinstance(notice, ManagerTerminalNotice) and notice.owner_id == source.owner_id
                and manager.owns_terminal_notice(notice)
                and notice.operation_id not in source.previous_operations
                and source.generation == self.controller.naming_generation
                and state.binding == active.binding == source.binding
                and notice.path == state.library_path == source.path)

    @property
    def reviewed_library(self) -> LoadedNamingLibrary | None:
        """Only the current Application LOAD, never a Manager's Library draft."""
        state, intent = self.session.state, self._selection
        if (intent is not None and intent.phase is SelectionPhase.REVIEW_READY
                and self._intent_current() and self.last_result is not None
                and self._request_current(self.last_result.request, state)
                and isinstance(state.library, LoadedNamingLibrary)
                and self.last_result.observation is state.library
                and self._manager_review_current(intent)):
            return state.library
        return None

    def _manager_review_current(self, intent):
        if intent.manager_notice is None:
            return True
        source = self._manager_source
        manager = source.manager() if source is not None else None
        if (manager is None or not isValid(manager)
                or source.owner_id != intent.manager_notice.owner_id
                or not manager.terminal_owner_available or manager.session.state.reconciliations
                or intent.manager_checkpoint is None):
            return False
        anchor, token = intent.manager_checkpoint
        history = manager.session.state.outcomes
        position = next((index for index, result in enumerate(history) if result is anchor), None)
        # Fail closed if bounded history no longer proves the observation lineage.
        # Equal-token reloads are harmless; A -> B -> A must not resurrect A's review.
        if position is None:
            return False
        if any(result.request.resource is Resource.LIBRARY
               and result.request.operation is Operation.LOAD
               and result.request.path == intent.library_path
               and (not isinstance(result.observation, LoadedNamingLibrary)
                    or result.observation.token != token)
               for result in history[position + 1:]):
            return False
        commits = tuple(notice for notice in manager.terminal_notices
                        if notice.operation is Operation.SAVE and notice.confirmed_committed
                        and notice.path == intent.library_path)
        return bool(commits) and commits[-1].result is intent.manager_notice.result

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
        if intent is not None and intent.connection is not None:
            return self._owner_current() and self._connection_current(intent)
        return (intent is not None and self._owner_current()
                and intent.generation == self.controller.naming_generation
                and intent.revision == self.controller.input_revision)

    def _dispatch_selection(self, action):
        intent = self._selection
        session, controller = self.session, self.controller
        state = self.session.state
        checkpoint = state
        generations = (state.binding_generation, state.draft_generation)
        previous_admission = self._admitting
        self._admitting = True
        try:
            # Own admission before notifying synchronous Qt callers. There is
            # not yet a Session request/Event, so close must stop dispatch here.
            self.changed.emit()
            state = self.session.state
            if (self._selection.identity != intent.identity or not self._intent_current()
                    or generations != (state.binding_generation, state.draft_generation)
                    or intent.connection is not None and (
                        self._selection is not intent or self.session.state is not state
                        or state.pending is not None)):
                if self._selection.identity == intent.identity:
                    self._selection = replace(self._selection, phase=SelectionPhase.OBSOLETE)
                    self._recovery_timer.stop()
                    self.changed.emit()
                return
            manager_review = intent.review_only and intent.manager_notice is not None
            if self._close_reservation is not None:
                self._selection_failure(StoreFailure("busy", "dispatch", self.session.binding_path))
                return
            cancelled_admission = self._cancelled_admission == intent.identity
            if self._closing or cancelled_admission or (not manager_review and self.controller.busy_task is not BusyTask.NONE):
                self._selection_failure(StoreFailure(
                    "selection_cancelled" if self._closing or cancelled_admission else "media_busy",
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
                failure = StoreFailure(getattr(error, "code", "unexpected_error"),
                    "dispatch", session.binding_path)
                if intent.connection is not None and not (
                        self.session is session and self.controller is controller
                        and session.state is checkpoint and self._connection_current(intent)):
                    # No ownership callback here: an exception cannot grant the
                    # old intent a newer Controller generation or Session base.
                    if self._selection is intent:
                        self._selection = replace(intent, phase=SelectionPhase.OBSOLETE, failure=failure)
                        self._recovery_timer.stop()
                        self.changed.emit()
                else:
                    self._selection_failure(failure)
        finally:
            # Session pending owns accepted submissions from here. Rejected or
            # cancelled admission leaves no permanent Host busy reservation.
            self._admitting = previous_admission
            if self._cancelled_admission == intent.identity:
                self._cancelled_admission = None

    def _selection_failure(self, failure):
        self._selection = replace(self._selection, phase=SelectionPhase.BLOCKED, failure=failure)
        if self._selection.connection is not None:
            code = "connection_saved_review_unavailable" if self._selection.committed_save else failure.code
            self.controller.set_naming_readiness(NamingReadiness.BLOCKED, error=code)
            # Only this callback-free, Host-owned gate transition advances the
            # recovery checkpoint. External/newer generations are never adopted.
            self._selection = replace(self._selection, generation=self.controller.naming_generation)
            if self.session.state.pending is None:
                self._recovery_timer.stop()
            self.changed.emit()
            return
        code = ("selection_saved_activation_unavailable" if self._selection.committed_save
                else failure.code)
        self.block(code)

    def _finish_selection_result(self, result, current, cancelled):
        intent = self._selection
        request = result.request
        if (request.resource is Resource.BINDING and request.operation is Operation.SAVE
                and result.outcome is Outcome.COMMITTED):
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
        manager_review = intent.review_only and intent.manager_notice is not None
        if not manager_review and self.controller.busy_task is not BusyTask.NONE:
            self._selection_failure(StoreFailure("media_busy", "activate", request.path))
            return
        try:
            if request.resource is Resource.BINDING:
                binding = self.session.state.binding
                if (not isinstance(binding, LoadedNamingBinding)
                        or binding.binding.mode is not NamingMode.SHARED
                        or Path(binding.binding.library_path) != intent.library_path):
                    raise NamingSessionError("connection_source_mismatch" if intent.connection is not None
                                             else "shared_binding_source_mismatch")
                if request.operation is Operation.SAVE:
                    if (result.outcome is not Outcome.COMMITTED
                            or binding.binding.selected_template_id != intent.candidate_id):
                        raise NamingSessionError("selection_commit_mismatch")
                elif not intent.review_only:
                    raise NamingSessionError("unexpected_selection_operation")
                if intent.connection is not None and binding.binding.selected_template_id != intent.candidate_id:
                    raise NamingSessionError("connection_source_mismatch")
                # During review keep the original candidate/base. Binding path is
                # fixed in this slice, so no draft rebase is needed for Library LOAD.
                self._selection = replace(self._selection, phase=SelectionPhase.RELOADING_LIBRARY,
                    review_id=None,
                    review_result=None, review_binding=binding if intent.connection is not None else None)
                self._dispatch_selection(self.session.load_library)
            else:
                if intent.connection is not None and request.operation is not Operation.LOAD:
                    raise NamingSessionError("unexpected_connection_operation")
                if intent.connection is not None and self.session.state.binding is not intent.review_binding:
                    raise NamingSessionError("connection_source_mismatch")
                snapshot = self._selection_snapshot()
                self._recovery_timer.stop()
                if intent.review_only or intent.connection is not None:
                    self._selection = replace(self._selection, phase=SelectionPhase.REVIEW_READY,
                        review_id=uuid4() if intent.connection is not None else intent.review_id,
                        review_result=result if intent.connection is not None else None)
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

    def adopt_selection_sources(self, intent_id: UUID, *, discard_working_text=False) -> None:
        """Explicitly adopt reviewed current values, not proof of an unknown Save."""
        if type(discard_working_text) is not bool:
            raise TypeError("Expected explicit discard consent")
        if self._selection is not None and self._selection.connection is not None:
            raise NamingSessionError("connection_adoption_not_available")
        controller, session = self.controller, self.session
        self._selection_idle(allow_dirty=discard_working_text)
        intent, state, result = self._selection, session.state, self.last_result
        if (intent is None or intent.identity != intent_id or not self._intent_current()
                or intent.phase is not SelectionPhase.REVIEW_READY
                or self.last_result is None
                or self.last_result.request.binding_generation != state.binding_generation
                or self.last_result.request.draft_generation != state.draft_generation):
            raise NamingSessionError("selection_review_required")
        snapshot = self._selection_snapshot()
        # _intent_current() invokes external ownership code. It may have closed
        # this Host or replaced its sources while returning True. From here to
        # activation, only callback-free local checks/validation are permitted.
        if (not isValid(self) or self.controller is not controller or self.session is not session
                or self._closing or self._close_reservation is not None or self._admitting
                or self._selection is not intent or session.state is not state
                or self.last_result is not result or state.pending is not None
                or intent.generation != controller.naming_generation
                or intent.revision != controller.input_revision
                or controller.busy_task is not BusyTask.NONE
                or result is None or not state.outcomes or state.outcomes[-1] is not result
                or result.request.operation is not Operation.LOAD
                or result.request.resource is not Resource.LIBRARY
                or result.request.path != intent.library_path
                or result.observation is not state.library
                or not self._manager_review_current(intent)):
            raise NamingSessionError("selection_review_required")
        for requirement in state.reconciliations:
            if requirement.observed != state.binding:
                raise NamingSessionError("reload_required")
        controller.apply_naming_configuration(snapshot)
        for requirement in state.reconciliations:
            self.session.acknowledge_reconciliation(requirement.result.request.operation_id)
        self.session.discard_draft(Resource.BINDING)
        self.session.set_binding_draft(state.binding.binding)
        self._selection = replace(intent, phase=SelectionPhase.ACTIVATED)
        if intent.manager_notice is not None:
            # Advance the existing registration as part of this owned adoption,
            # before synchronous observers can submit a subsequent Manager Save.
            self._manager_source = replace(self._manager_source,
                generation=self.controller.naming_generation, binding=state.binding)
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
        if self._close_reservation is not None:
            return False
        was_closing = self._closing
        self._closing = True
        permitted = self.session.request_close() and not self._admitting
        if not permitted:
            if not was_closing and not self._admitting:
                self.changed.emit()
        else:
            self._recovery_timer.stop()
        return permitted

    def cancel_close_admission(self):
        """Cancel only the current not-yet-submitted intent, without sealing.

        Coordinator has already vetoed close. No event, result or Session request
        is invented; dispatch observes this ID before any IO, then clears it.
        """
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        if (self._admitting and self._initialization is not None
                and self._initialization.phase is InitializationPhase.INITIALIZING
                and self._initialization.request is None):
            self._cancelled_admission = self._initialization.identity
        elif self._admitting and self._selection is not None:
            self._cancelled_admission = self._selection.identity
        elif self._admitting and self._candidate is not None:
            self._cancelled_admission = self._candidate.identity

    def close_preflight(self):
        """Read-only checkpoint; its ownership predicate may synchronously reenter."""
        if get_ident() != self._owner_thread:
            raise NamingSessionError("wrong_thread")
        # Evaluate external ownership before collecting local fields, not in
        # the middle of a snapshot that could then contain mixed-time state.
        return self._close_preflight(bool(self._owner_current()))

    def _close_preflight(self, current):
        state = self.session.state
        return NamingClosePreflight(ref(self), self._close_checkpoint(current),
            pending=state.pending is not None, admitting=self._admitting,
            unresolved=bool(state.reconciliations),
            media_busy=self.controller.busy_task is not BusyTask.NONE)

    def _close_checkpoint(self, current):
        return (self.session.state, self._closing, self._admitting, self._selection, self._candidate, self._initialization,
                self.controller.naming_generation, self.controller.input_revision,
                self.controller.busy_task, current)

    def _close_checkpoint_current(self, check):
        return (check.owner() is self and self._owner_current()
                and self._close_checkpoint_current_without_callbacks(check))

    def _close_checkpoint_current_without_callbacks(self, check):
        return check.owner() is self and check == self._close_preflight(True)

    def _seal_naming_close(self):
        self._closing = True
        self._recovery_timer.stop()

    @property
    def status_text(self):
        state = self.controller.naming_readiness
        if self.delivery_failure:
            return "命名設定結果交付失敗；保留操作並等待復原：" + self.delivery_failure
        return {
            NamingReadiness.PENDING: "正在載入命名設定…",
            NamingReadiness.LEGACY_READY: "本機命名設定已就緒",
            NamingReadiness.SHARED_READY: (
                "共享命名設定已就緒；範本／藝人別名／標題清理可至「管理範本與規則…」"
                "編輯並明確保存 Library。本機規則編輯器不可修改共享規則。"),
            NamingReadiness.BLOCKED: "命名設定無法使用：" + (self.controller.naming_error or ""),
        }[state]

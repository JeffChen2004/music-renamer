"""Qt-independent, owner-thread naming drafts and explicit Store operations.

No controller activation, media operations, file IO, or automatic migration.
Requests/results are immutable; cancellation is a separate control channel.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from threading import Event, get_ident
from typing import Callable, Protocol
from uuid import UUID, uuid4

from music_renamer_core.naming_library import NamingLibrary
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
)


class Resource(Enum):
    LIBRARY = "library"


class Operation(Enum):
    LOAD = "load"
    INITIALIZE = "initialize"
    SAVE = "save"


class Outcome(Enum):
    READ_ONLY = "read_only"
    COMMITTED = "committed"
    NOT_COMMITTED = "not_committed"
    UNKNOWN = "unknown"


class NamingSessionError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class SubmissionRejected(NamingSessionError):
    """Runner guarantees that the operation has NOT started."""


def _path(value: str | Path) -> Path:
    # Official pure spelling admission only; native admission stays in Store IO.
    return NamingLibraryStore(value).path


Loaded = LoadedNamingLibrary
Missing = MissingNamingLibrary
Observation = Loaded | Missing
Candidate = NamingLibrary
Expected = LibraryToken


@dataclass(frozen=True, slots=True)
class StoreRequest:
    resource: Resource
    operation: Operation
    path: Path
    draft_generation: int
    candidate: Candidate | None = None
    expected: Expected | None = None
    timeout: float = 5.0
    reconciliation: bool = False
    operation_id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        if not isinstance(self.resource, Resource) or not isinstance(self.operation, Operation):
            raise TypeError("Invalid operation/resource")
        if not isinstance(self.path, Path) or _path(self.path) != self.path:
            raise ValueError("Expected admitted absolute Path")
        if (not isinstance(self.operation_id, UUID) or type(self.reconciliation) is not bool
                or type(self.draft_generation) is not int or self.draft_generation < 0):
            raise ValueError("Invalid request identity/generation")
        if (isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float))
                or not math.isfinite(self.timeout) or self.timeout < 0):
            raise ValueError("Expected bounded non-negative timeout")
        if self.operation is Operation.LOAD:
            if self.candidate is not None or self.expected is not None:
                raise ValueError("Load has no candidate/token")
            return
        if self.reconciliation:
            raise ValueError("Reconciliation must be read-only")
        if not isinstance(self.candidate, NamingLibrary):
            raise TypeError("Invalid candidate")
        if self.operation is Operation.INITIALIZE:
            if (self.expected is not None
                    or self.candidate.revision != 0):
                raise ValueError("Only Library revision-zero initialization is supported")
        else:
            if not isinstance(self.expected, LibraryToken) or self.expected.path != self.path:
                raise ValueError("Expected token/observation for this resource")
            if self.candidate.revision != self.expected.revision:
                raise ValueError("Candidate must retain base revision")


@dataclass(frozen=True, slots=True)
class ErrorDetail:
    """Immutable diagnostic chain, including original domain issue representations."""

    type_name: str
    message: str
    code: str | None = None
    field: str | None = None
    issues: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (not isinstance(self.type_name, str) or not isinstance(self.message, str)
                or any(x is not None and not isinstance(x, str) for x in (self.code, self.field))
                or not isinstance(self.issues, tuple) or any(not isinstance(x, str) for x in self.issues)):
            raise TypeError("Expected immutable error detail")


@dataclass(frozen=True, slots=True)
class StoreFailure:
    code: str
    operation: str
    path: Path
    details: tuple[ErrorDetail, ...] = ()

    def __post_init__(self) -> None:
        if (not isinstance(self.code, str) or not isinstance(self.operation, str)
                or not isinstance(self.path, Path) or not self.path.is_absolute()
                or not isinstance(self.details, tuple)
                or any(not isinstance(x, ErrorDetail) for x in self.details)):
            raise TypeError("Expected immutable Store failure")


@dataclass(frozen=True, slots=True)
class StoreResult:
    request: StoreRequest
    outcome: Outcome
    observation: Observation | None = None
    failure: StoreFailure | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request, StoreRequest) or not isinstance(self.outcome, Outcome):
            raise TypeError("Invalid result identity/outcome")
        if (self.observation is None) == (self.failure is None):
            raise ValueError("Exactly one observation or failure is required")
        read = self.request.operation is Operation.LOAD
        if read != (self.outcome is Outcome.READ_ONLY):
            raise ValueError("Read/write outcome mismatch")
        if self.failure is not None:
            if not isinstance(self.failure, StoreFailure) or self.outcome is Outcome.COMMITTED:
                raise TypeError("Invalid failure result")
            if not read and self.failure.code == "commit_outcome_unknown" and self.outcome is not Outcome.UNKNOWN:
                raise ValueError("Unknown commitment requires UNKNOWN outcome")
            return
        classes = (LoadedNamingLibrary, MissingNamingLibrary)
        if not isinstance(self.observation, classes):
            raise TypeError("Wrong resource payload")
        path = self.observation.token.path if isinstance(self.observation, LoadedNamingLibrary) else self.observation.path
        if path != self.request.path:
            raise ValueError("Payload belongs to another resource path")
        if not read and (self.outcome is not Outcome.COMMITTED or not isinstance(self.observation, classes[0])):
            raise ValueError("Write success requires confirmed Loaded payload")


@dataclass(frozen=True, slots=True)
class Unavailable:
    path: Path
    failure: StoreFailure

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path) or not self.path.is_absolute() or not isinstance(self.failure, StoreFailure):
            raise TypeError("Invalid unavailable observation")


@dataclass(frozen=True, slots=True)
class LibraryDraft:
    path: Path
    library: NamingLibrary
    base_token: LibraryToken | None

    def __post_init__(self) -> None:
        if (not isinstance(self.path, Path) or not self.path.is_absolute()
                or not isinstance(self.library, NamingLibrary)
                or self.base_token is not None and not isinstance(self.base_token, LibraryToken)):
            raise TypeError("Invalid Library draft")
        if self.base_token is not None and (self.base_token.path != self.path or self.base_token.revision != self.library.revision):
            raise ValueError("Library draft must retain its path/revision base")


@dataclass(frozen=True, slots=True)
class Reconciliation:
    result: StoreResult
    observed: Observation | None = None

    def __post_init__(self) -> None:
        if (not isinstance(self.result, StoreResult)
                or self.observed is not None and not isinstance(self.observed,
                    (LoadedNamingLibrary, MissingNamingLibrary))):
            raise TypeError("Invalid reconciliation")


@dataclass(frozen=True, slots=True)
class SessionState:
    library_path: Path | None = None
    library: LoadedNamingLibrary | MissingNamingLibrary | Unavailable | None = None
    library_draft: LibraryDraft | None = None
    draft_generation: int = 0
    pending: StoreRequest | None = None
    cancellation_requested: bool = False
    outcomes: tuple[StoreResult, ...] = ()
    reconciliations: tuple[Reconciliation, ...] = ()

    def __post_init__(self) -> None:
        fields = ((self.library, (LoadedNamingLibrary, MissingNamingLibrary, Unavailable)),
                  (self.library_draft, (LibraryDraft,)),
                  (self.pending, (StoreRequest,)))
        if any(value is not None and not isinstance(value, classes) for value, classes in fields):
            raise TypeError("Expected typed immutable session models")
        if (self.library_path is not None and (not isinstance(self.library_path, Path) or not self.library_path.is_absolute())
                or type(self.cancellation_requested) is not bool
                or type(self.draft_generation) is not int or self.draft_generation < 0):
            raise ValueError("Invalid session path/generation/cancellation")
        for collection, cls in ((self.outcomes, StoreResult), (self.reconciliations, Reconciliation)):
            if not isinstance(collection, tuple) or any(not isinstance(x, cls) for x in collection):
                raise TypeError("Expected typed immutable session tuples")


class StoreRunner(Protocol):
    def submit(self, request: StoreRequest, cancellation: Event,
               on_result: Callable[[StoreResult], object]) -> None:
        """Accept single-flight work, or raise SubmissionRejected before starting."""
        ...


class NamingSession:
    """Owner-thread state machine. Constructing a session never dispatches IO."""

    def __init__(self, runner: StoreRunner, *, library_path: str | Path) -> None:
        self._runner = runner
        self._owner = get_ident()
        self._state = SessionState(library_path=_path(library_path))
        self._cancellation: Event | None = None

    @property
    def state(self) -> SessionState:
        return self._state

    def _check_owner(self) -> None:
        if get_ident() != self._owner:
            raise NamingSessionError("wrong_thread")

    def _edit(self, resource: Resource) -> None:
        self._check_owner()
        pending = self.state.pending
        if pending and pending.resource is resource and pending.operation is not Operation.LOAD:
            raise NamingSessionError("busy")

    def set_library_draft(self, candidate: NamingLibrary) -> None:
        self._edit(Resource.LIBRARY)
        if not isinstance(candidate, NamingLibrary):
            raise TypeError("Expected NamingLibrary")
        path = self.state.library_path
        if path is None:
            raise NamingSessionError("no_library_path")
        previous = self.state.library_draft
        if previous:
            if previous.path != path:
                raise NamingSessionError("draft_path_mismatch")
            base = previous.base_token
        else:
            observation = self.state.library
            if isinstance(observation, LoadedNamingLibrary):
                base = observation.token
            elif isinstance(observation, MissingNamingLibrary):
                base = None
            else:
                raise NamingSessionError("load_required")
        if candidate.revision != (base.revision if base else 0):
            raise NamingSessionError("invalid_revision")
        self._state = replace(self.state, library_draft=LibraryDraft(path, candidate, base),
                              draft_generation=self.state.draft_generation + 1)

    def discard_draft(self, resource: Resource) -> None:
        """Explicit user decision; subsequent edits use the observed snapshot."""
        if not isinstance(resource, Resource):
            raise TypeError("Expected Resource")
        self._edit(resource)
        self._state = replace(self.state, library_draft=None, draft_generation=self.state.draft_generation + 1)

    def load_library(self) -> StoreRequest:
        return self._begin(Resource.LIBRARY, Operation.LOAD, self.state.library_path)

    def initialize_library(self, *, timeout: float = 5.0) -> StoreRequest:
        self._idle()
        draft = self.state.library_draft
        if draft is None or draft.base_token is not None or not isinstance(self.state.library, MissingNamingLibrary):
            raise NamingSessionError("missing_observation_required")
        return self._begin(Resource.LIBRARY, Operation.INITIALIZE, draft.path, draft.library, timeout=timeout)

    def save_library(self, *, timeout: float = 5.0) -> StoreRequest:
        self._idle()
        draft = self.state.library_draft
        if draft is None or draft.base_token is None:
            raise NamingSessionError("loaded_draft_required")
        return self._begin(Resource.LIBRARY, Operation.SAVE, draft.path, draft.library, draft.base_token, timeout)

    def _begin(self, resource: Resource, operation: Operation, path: Path | None,
               candidate: Candidate | None = None, expected: Expected | None = None,
               timeout: float = 5.0, *, reconciliation: bool = False) -> StoreRequest:
        self._idle()
        if path is None:
            raise NamingSessionError("no_library_path")
        if resource is Resource.LIBRARY and operation is not Operation.LOAD and path != self.state.library_path:
            raise NamingSessionError("draft_path_mismatch")
        if operation is not Operation.LOAD and any(
                x.result.request.resource is resource and x.result.request.path == path
                for x in self.state.reconciliations):
            raise NamingSessionError("reconciliation_required")
        request = StoreRequest(resource, operation, path, self.state.draft_generation, candidate, expected, timeout, reconciliation)
        cancellation = Event()
        self._cancellation = cancellation
        self._state = replace(self.state, pending=request, cancellation_requested=False)
        try:
            self._runner.submit(request, cancellation, self.accept_result)
        except SubmissionRejected as error:
            outcome = Outcome.READ_ONLY if operation is Operation.LOAD else Outcome.NOT_COMMITTED
            self.accept_result(StoreResult(request, outcome, failure=StoreFailure(error.code, "submit", path)))
        except Exception:
            # Acceptance is ambiguous. Keep ownership until a terminal result; never retry.
            self.cancel()
            raise
        return request

    def _idle(self) -> None:
        self._check_owner()
        if self.state.pending is not None:
            raise NamingSessionError("busy")

    def accept_result(self, result: StoreResult) -> bool:
        self._check_owner()
        if not isinstance(result, StoreResult):
            raise TypeError("Expected StoreResult")
        if self.state.pending != result.request:
            return False
        request = result.request
        current = request.draft_generation == self.state.draft_generation
        requirements = self.state.reconciliations
        if result.outcome is Outcome.UNKNOWN or (result.failure and result.failure.code == "stale_save"):
            requirements += (Reconciliation(result),)
        if request.reconciliation and result.observation is not None:
            requirements = tuple(replace(x, observed=result.observation)
                                 if x.result.request.resource is request.resource and x.result.request.path == request.path
                                 else x for x in requirements)
        self._state = replace(self.state, pending=None, cancellation_requested=False,
                              outcomes=(self.state.outcomes + (result,))[-32:], reconciliations=requirements)
        self._cancellation = None
        if not current or request.path != self.state.library_path:
            return True
        observation = result.observation
        if observation is None:
            if request.operation is Operation.LOAD:
                self._state = replace(self.state, library=Unavailable(request.path, result.failure))
            return True
        self._state = replace(self.state, library=observation)
        if result.outcome is Outcome.COMMITTED:
            self._state = replace(self.state, library_draft=LibraryDraft(request.path, observation.library, observation.token))
        return True

    def reconcile(self, operation_id: UUID) -> StoreRequest:
        self._check_owner()
        requirement = next((x for x in self.state.reconciliations if x.result.request.operation_id == operation_id), None)
        if requirement is None:
            raise NamingSessionError("unknown_operation")
        request = requirement.result.request
        return self._begin(request.resource, Operation.LOAD, request.path, reconciliation=True)

    def acknowledge_reconciliation(self, operation_id: UUID) -> None:
        self._check_owner()
        requirement = next((x for x in self.state.reconciliations if x.result.request.operation_id == operation_id), None)
        if requirement is None or requirement.observed is None:
            raise NamingSessionError("reload_required")
        self._state = replace(self.state, reconciliations=tuple(x for x in self.state.reconciliations if x is not requirement))

    def cancel(self) -> bool:
        self._check_owner()
        if self._cancellation is None:
            return False
        self._cancellation.set()
        self._state = replace(self.state, cancellation_requested=True)
        return True

    def request_close(self) -> bool:
        """False means keep owner/runner alive and process events until completion.

        True permits closing, but does not erase any unknown reconciliation state.
        This is a policy API, not the production Main Window close guard.
        """
        self._check_owner()
        if self.state.pending is not None:
            self.cancel()
            return False
        return True

"""Container-independent data models used by the renamer core."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from .context_resolution import TemplateContextResolution


@dataclass(frozen=True, slots=True)
class TrackMetadata:
    """Container-normalized raw logical metadata preserving embedded values."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    track_number: str | None = None
    date: str | None = None
    youtube_id: str | None = None
    source_url: str | None = None
    playlist_title: str | None = None
    playlist_index: str | None = None
    playlist_id: str | None = None
    source_format_id: str | None = None
    source_codec: str | None = None
    source_abr: str | None = None
    source_client: str | None = None
    source_quality: str | None = None
    download_date: str | None = None

    def template_values(self) -> dict[str, str | None]:
        """Return all current fields for template rendering."""

        return asdict(self)


@dataclass(frozen=True, slots=True)
class MetadataTransformation:
    """One deterministic change between raw and effective metadata."""

    field: str
    before: str | None
    after: str | None
    kind: str
    rule_key: str | None = None


@dataclass(frozen=True, slots=True)
class MetadataResolution:
    """Preserve raw metadata alongside effective values and their trace."""

    raw_metadata: TrackMetadata
    effective_metadata: TrackMetadata
    transformations: tuple[MetadataTransformation, ...] = ()


class RenameStatus(str, Enum):
    READY = "ready"
    WARNING = "warning"
    ERROR = "error"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class FileIdentitySnapshot:
    """Portable subset of a regular file's identity and change indicators."""

    device_id: int | None
    file_id: int | None
    size: int
    mtime_ns: int


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """A structured planner or preflight diagnostic."""

    code: str
    message: str
    path: Path | None = None
    item_id: UUID | None = None


class DependencyKind(str, Enum):
    INDEPENDENT = "independent"
    CHAIN = "chain"
    CYCLE = "cycle"
    CASE_ONLY = "case_only"


@dataclass(frozen=True, slots=True)
class RenameDependency:
    kind: DependencyKind
    item_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class RenamePlanItem:
    source_path: Path
    destination_path: Path | None
    metadata: TrackMetadata | None
    status: RenameStatus
    item_id: UUID = field(default_factory=uuid4)
    source_identity: FileIdentitySnapshot | None = None
    resolution: MetadataResolution | None = None
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    issues: tuple[ValidationIssue, ...] = ()
    context_resolution: TemplateContextResolution | None = None

    def __post_init__(self) -> None:
        if self.context_resolution is not None:
            # Local import avoids the context/model dependency cycle.
            from .context_resolution import TemplateContextResolution

            if not isinstance(self.context_resolution, TemplateContextResolution):
                raise TypeError("context_resolution must be TemplateContextResolution")
            final_resolution = self.context_resolution.metadata_resolution
            if self.resolution is None:
                object.__setattr__(self, "resolution", final_resolution)
            elif self.resolution is not final_resolution:
                raise ValueError("resolution must be the context's final metadata_resolution object")
        if (
            self.resolution is not None
            and self.metadata is not self.resolution.raw_metadata
        ):
            raise ValueError(
                "RenamePlanItem.metadata must be the resolution raw_metadata object"
            )

    @property
    def effective_metadata(self) -> TrackMetadata | None:
        if self.resolution is not None:
            return self.resolution.effective_metadata
        return self.metadata

    @property
    def transformations(self) -> tuple[MetadataTransformation, ...]:
        if self.resolution is None:
            return ()
        return self.resolution.transformations


@dataclass(frozen=True, slots=True)
class RenamePlan:
    """A dry-run result. It deliberately has no execute/apply method."""

    items: tuple[RenamePlanItem, ...]
    plan_id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    dependencies: tuple[RenameDependency, ...] = ()

    @property
    def is_safe(self) -> bool:
        return all(item.status is not RenameStatus.ERROR for item in self.items)


@dataclass(frozen=True, slots=True)
class PreflightResult:
    plan_id: UUID
    checked_at: datetime
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def is_valid(self) -> bool:
        return not self.issues


class TransactionOutcome(str, Enum):
    NO_OP = "no_op"
    PREFLIGHT_REJECTED = "preflight_rejected"
    SUCCEEDED = "succeeded"
    FAILED_ROLLED_BACK = "failed_rolled_back"
    FAILED_ROLLBACK_INCOMPLETE = "failed_rollback_incomplete"


class ForwardState(str, Enum):
    NOT_APPLICABLE = "not_applicable"
    NOT_STARTED = "not_started"
    STAGED = "staged"
    COMMITTED = "committed"
    FAILED = "failed"


class RollbackState(str, Enum):
    NOT_NEEDED = "not_needed"
    NOT_ATTEMPTED = "not_attempted"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class FinalLocation(str, Enum):
    SOURCE = "source"
    TEMPORARY = "temporary"
    DESTINATION = "destination"
    MISSING = "missing"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class OperationError:
    code: str
    message: str
    exception_type: str | None = None
    errno: int | None = None
    winerror: int | None = None
    path: Path | None = None


@dataclass(frozen=True, slots=True)
class RenameOperationResult:
    item_id: UUID
    source_path: Path
    temporary_path: Path | None
    destination_path: Path | None
    forward_state: ForwardState
    forward_error: OperationError | None
    rollback_state: RollbackState
    rollback_error: OperationError | None
    final_location: FinalLocation
    final_path: Path | None
    post_execution_identity: FileIdentitySnapshot | None = None


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    transaction_id: UUID
    plan_id: UUID
    started_at: datetime
    finished_at: datetime
    outcome: TransactionOutcome
    operations: tuple[RenameOperationResult, ...]
    preflight_issues: tuple[ValidationIssue, ...] = ()


class UndoOutcome(str, Enum):
    SUCCEEDED = "succeeded"
    PREFLIGHT_REJECTED = "preflight_rejected"
    FAILED_RESTORED = "failed_restored"
    FAILED_RESTORE_INCOMPLETE = "failed_restore_incomplete"


class UndoState(str, Enum):
    NOT_APPLICABLE = "not_applicable"
    NOT_STARTED = "not_started"
    STAGED = "staged"
    RESTORED = "restored"
    FAILED = "failed"


class CompensationState(str, Enum):
    NOT_NEEDED = "not_needed"
    NOT_ATTEMPTED = "not_attempted"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class UndoOperationResult:
    item_id: UUID
    destination_path: Path | None
    temporary_path: Path | None
    source_path: Path
    undo_state: UndoState
    undo_error: OperationError | None
    compensation_state: CompensationState
    compensation_errors: tuple[OperationError, ...]
    final_location: FinalLocation
    final_path: Path | None


@dataclass(frozen=True, slots=True)
class UndoResult:
    undo_id: UUID
    transaction_id: UUID
    started_at: datetime
    finished_at: datetime
    outcome: UndoOutcome
    operations: tuple[UndoOperationResult, ...]
    preflight_issues: tuple[ValidationIssue, ...] = ()

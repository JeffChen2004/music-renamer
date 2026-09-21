"""Public API for Music Renamer Core."""

from .identity import FileIdentityError, capture_file_identity
from .executor import RenameExecutor
from .filesystem import FileSystem, LocalFileSystem, RenamePhase

from .metadata import (
    MetadataReadError,
    MutagenMetadataReader,
    UnsupportedAudioFormatError,
    normalize_m4a_tags,
    normalize_opus_tags,
)
from .models import (
    DependencyKind,
    ExecutionResult,
    FileIdentitySnapshot,
    FinalLocation,
    ForwardState,
    OperationError,
    PreflightResult,
    RenameDependency,
    RenameOperationResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    RollbackState,
    TrackMetadata,
    TransactionOutcome,
    ValidationIssue,
)
from .planner import RenamePlanner
from .preflight import preflight
from .sanitization import sanitize_windows_stem
from .templates import (
    FilenameTemplate,
    MissingTemplateValueError,
    TemplateError,
)

__all__ = [
    "DependencyKind",
    "ExecutionResult",
    "FileSystem",
    "FileIdentityError",
    "FileIdentitySnapshot",
    "FinalLocation",
    "FilenameTemplate",
    "ForwardState",
    "LocalFileSystem",
    "MetadataReadError",
    "MissingTemplateValueError",
    "MutagenMetadataReader",
    "OperationError",
    "PreflightResult",
    "RenameDependency",
    "RenameExecutor",
    "RenameOperationResult",
    "RenamePlan",
    "RenamePlanItem",
    "RenamePlanner",
    "RenameStatus",
    "RenamePhase",
    "RollbackState",
    "TemplateError",
    "TrackMetadata",
    "TransactionOutcome",
    "UnsupportedAudioFormatError",
    "ValidationIssue",
    "capture_file_identity",
    "normalize_m4a_tags",
    "normalize_opus_tags",
    "preflight",
    "sanitize_windows_stem",
]

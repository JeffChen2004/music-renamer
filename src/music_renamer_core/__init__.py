"""Public API for Music Renamer Core."""

from .identity import FileIdentityError, capture_file_identity

from .metadata import (
    MetadataReadError,
    MutagenMetadataReader,
    UnsupportedAudioFormatError,
    normalize_m4a_tags,
    normalize_opus_tags,
)
from .models import (
    DependencyKind,
    FileIdentitySnapshot,
    PreflightResult,
    RenameDependency,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TrackMetadata,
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
    "FileIdentityError",
    "FileIdentitySnapshot",
    "FilenameTemplate",
    "MetadataReadError",
    "MissingTemplateValueError",
    "MutagenMetadataReader",
    "PreflightResult",
    "RenameDependency",
    "RenamePlan",
    "RenamePlanItem",
    "RenamePlanner",
    "RenameStatus",
    "TemplateError",
    "TrackMetadata",
    "UnsupportedAudioFormatError",
    "ValidationIssue",
    "capture_file_identity",
    "normalize_m4a_tags",
    "normalize_opus_tags",
    "preflight",
    "sanitize_windows_stem",
]

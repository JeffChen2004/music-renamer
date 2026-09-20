"""Public API for Music Renamer Core v0.1."""

from .metadata import (
    MetadataReadError,
    MutagenMetadataReader,
    UnsupportedAudioFormatError,
    normalize_m4a_tags,
    normalize_opus_tags,
)
from .models import RenamePlan, RenamePlanItem, RenameStatus, TrackMetadata
from .planner import RenamePlanner
from .sanitization import sanitize_windows_stem
from .templates import (
    FilenameTemplate,
    MissingTemplateValueError,
    TemplateError,
)

__all__ = [
    "FilenameTemplate",
    "MetadataReadError",
    "MissingTemplateValueError",
    "MutagenMetadataReader",
    "RenamePlan",
    "RenamePlanItem",
    "RenamePlanner",
    "RenameStatus",
    "TemplateError",
    "TrackMetadata",
    "UnsupportedAudioFormatError",
    "normalize_m4a_tags",
    "normalize_opus_tags",
    "sanitize_windows_stem",
]


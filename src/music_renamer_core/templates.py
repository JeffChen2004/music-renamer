"""Validated filename templates built on normalized metadata fields."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from enum import Enum
from string import Formatter

from .models import TrackMetadata


class TemplateError(ValueError):
    pass


class MissingTemplateValueError(TemplateError):
    def __init__(self, missing_fields: tuple[str, ...]) -> None:
        self.missing_fields = missing_fields
        super().__init__("Missing metadata: " + ", ".join(missing_fields))


class TemplateFieldSource(Enum):
    """Source namespace for a public filename-template field."""

    METADATA = "metadata"
    DERIVED = "derived"


@dataclass(frozen=True, slots=True)
class DerivedTemplateFields:
    """Typed container reserved for future derived template fields."""


@dataclass(frozen=True, slots=True)
class TemplateContext:
    """Immutable values available to filename-template rendering."""

    metadata: TrackMetadata
    derived: DerivedTemplateFields = field(default_factory=DerivedTemplateFields)

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, TrackMetadata):
            raise TypeError("metadata must be TrackMetadata")
        if not isinstance(self.derived, DerivedTemplateFields):
            raise TypeError("derived must be DerivedTemplateFields")


@dataclass(frozen=True, slots=True)
class TemplateFieldDefinition:
    """Explicit public definition of a filename-template field."""

    name: str
    source: TemplateFieldSource
    attribute: str


TEMPLATE_FIELD_DEFINITIONS = (
    TemplateFieldDefinition("title", TemplateFieldSource.METADATA, "title"),
    TemplateFieldDefinition("artist", TemplateFieldSource.METADATA, "artist"),
    TemplateFieldDefinition("album", TemplateFieldSource.METADATA, "album"),
    TemplateFieldDefinition(
        "track_number", TemplateFieldSource.METADATA, "track_number"
    ),
    TemplateFieldDefinition("date", TemplateFieldSource.METADATA, "date"),
    TemplateFieldDefinition(
        "youtube_id", TemplateFieldSource.METADATA, "youtube_id"
    ),
    TemplateFieldDefinition(
        "source_url", TemplateFieldSource.METADATA, "source_url"
    ),
    TemplateFieldDefinition(
        "playlist_title", TemplateFieldSource.METADATA, "playlist_title"
    ),
    TemplateFieldDefinition(
        "playlist_index", TemplateFieldSource.METADATA, "playlist_index"
    ),
    TemplateFieldDefinition(
        "playlist_id", TemplateFieldSource.METADATA, "playlist_id"
    ),
    TemplateFieldDefinition(
        "source_format_id", TemplateFieldSource.METADATA, "source_format_id"
    ),
    TemplateFieldDefinition(
        "source_codec", TemplateFieldSource.METADATA, "source_codec"
    ),
    TemplateFieldDefinition(
        "source_abr", TemplateFieldSource.METADATA, "source_abr"
    ),
    TemplateFieldDefinition(
        "source_client", TemplateFieldSource.METADATA, "source_client"
    ),
    TemplateFieldDefinition(
        "source_quality", TemplateFieldSource.METADATA, "source_quality"
    ),
    TemplateFieldDefinition(
        "download_date", TemplateFieldSource.METADATA, "download_date"
    ),
)


_TEMPLATE_FIELD_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


def _validate_template_field_definitions(
    definitions: tuple[TemplateFieldDefinition, ...],
) -> None:
    source_attributes = {
        TemplateFieldSource.METADATA: {
            field.name for field in fields(TrackMetadata)
        },
        TemplateFieldSource.DERIVED: {
            field.name for field in fields(DerivedTemplateFields)
        },
    }
    seen_names: set[str] = set()

    for definition in definitions:
        if not isinstance(definition, TemplateFieldDefinition):
            raise TypeError("template field catalog entries must be definitions")
        if not _TEMPLATE_FIELD_NAME_PATTERN.fullmatch(definition.name):
            raise ValueError(
                f"invalid template field name: {definition.name!r}"
            )
        if definition.name in seen_names:
            raise ValueError(
                f"duplicate template field name: {definition.name!r}"
            )
        seen_names.add(definition.name)

        if definition.source not in source_attributes:
            raise ValueError(
                f"invalid source for template field {definition.name!r}"
            )
        if definition.attribute not in source_attributes[definition.source]:
            raise ValueError(
                f"unknown {definition.source.value} attribute for template field "
                f"{definition.name!r}: {definition.attribute!r}"
            )


_validate_template_field_definitions(TEMPLATE_FIELD_DEFINITIONS)

SUPPORTED_TEMPLATE_FIELDS = tuple(
    definition.name for definition in TEMPLATE_FIELD_DEFINITIONS
)
_ALLOWED_FIELDS = frozenset(SUPPORTED_TEMPLATE_FIELDS)


def _resolve_template_values(
    context: TemplateContext,
) -> dict[str, str | None]:
    values: dict[str, str | None] = {}
    for definition in TEMPLATE_FIELD_DEFINITIONS:
        if definition.source is TemplateFieldSource.METADATA:
            source = context.metadata
        elif definition.source is TemplateFieldSource.DERIVED:
            source = context.derived
        else:
            raise ValueError(
                f"invalid source for template field {definition.name!r}"
            )
        values[definition.name] = getattr(source, definition.attribute)
    return values


@dataclass(frozen=True, slots=True)
class TemplateValidationIssue:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class TemplateValidationResult:
    is_valid: bool
    used_fields: tuple[str, ...]
    issues: tuple[TemplateValidationIssue, ...]


def _invalid_result(code: str, message: str) -> TemplateValidationResult:
    return TemplateValidationResult(
        is_valid=False,
        used_fields=(),
        issues=(TemplateValidationIssue(code, message),),
    )


def _validate_pattern(pattern: str) -> TemplateValidationResult:
    if not pattern.strip():
        return _invalid_result(
            "empty_template",
            "Template must contain at least one metadata placeholder",
        )

    used_fields: list[str] = []
    try:
        parsed = Formatter().parse(pattern)
        for _, field_name, format_spec, conversion in parsed:
            if field_name is None:
                continue
            if not field_name or field_name not in _ALLOWED_FIELDS:
                if "[" in field_name or "]" in field_name:
                    code = "unsupported_index_access"
                elif "." in field_name:
                    code = "unsupported_attribute_access"
                else:
                    code = "unknown_placeholder"
                return _invalid_result(
                    code,
                    f"Unknown placeholder: {field_name!r}",
                )
            if conversion:
                return _invalid_result(
                    "unsupported_conversion",
                    "Format specs and conversions are not supported",
                )
            if format_spec:
                return _invalid_result(
                    "unsupported_format_spec",
                    "Format specs and conversions are not supported",
                )
            used_fields.append(field_name)
    except ValueError as exc:
        return _invalid_result(
            "malformed_template",
            f"Invalid template: {exc}",
        )

    if not used_fields:
        return _invalid_result(
            "no_placeholder",
            "Template must contain at least one metadata placeholder",
        )
    return TemplateValidationResult(
        is_valid=True,
        used_fields=tuple(dict.fromkeys(used_fields)),
        issues=(),
    )


def validate_filename_template(pattern: str) -> TemplateValidationResult:
    """Validate a filename template without rendering metadata."""

    return _validate_pattern(pattern)


@dataclass(frozen=True, slots=True)
class FilenameTemplate:
    pattern: str = "{artist} - {title}"
    _used_fields: tuple[str, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        validation = _validate_pattern(self.pattern)
        if not validation.is_valid:
            raise TemplateError(validation.issues[0].message)
        object.__setattr__(self, "_used_fields", validation.used_fields)

    @property
    def used_fields(self) -> tuple[str, ...]:
        return self._used_fields

    def render(self, metadata: TrackMetadata) -> str:
        return self.render_context(TemplateContext(metadata=metadata))

    def render_context(self, context: TemplateContext) -> str:
        values = _resolve_template_values(context)
        missing = tuple(
            field for field in self.used_fields if values[field] in (None, "")
        )
        if missing:
            raise MissingTemplateValueError(missing)
        return self.pattern.format_map(values)

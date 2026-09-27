"""Validated filename templates built on normalized metadata fields."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from string import Formatter

from .models import TrackMetadata


class TemplateError(ValueError):
    pass


class MissingTemplateValueError(TemplateError):
    def __init__(self, missing_fields: tuple[str, ...]) -> None:
        self.missing_fields = missing_fields
        super().__init__("Missing metadata: " + ", ".join(missing_fields))


SUPPORTED_TEMPLATE_FIELDS = tuple(field.name for field in fields(TrackMetadata))
_ALLOWED_FIELDS = frozenset(SUPPORTED_TEMPLATE_FIELDS)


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
        values = metadata.template_values()
        missing = tuple(
            field for field in self.used_fields if values.get(field) in (None, "")
        )
        if missing:
            raise MissingTemplateValueError(missing)
        return self.pattern.format_map(values)

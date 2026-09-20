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


_ALLOWED_FIELDS = frozenset(field.name for field in fields(TrackMetadata))


@dataclass(frozen=True, slots=True)
class FilenameTemplate:
    pattern: str = "{artist} - {title}"
    _used_fields: tuple[str, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        used_fields: list[str] = []
        try:
            parsed = Formatter().parse(self.pattern)
            for _, field_name, format_spec, conversion in parsed:
                if field_name is None:
                    continue
                if not field_name or field_name not in _ALLOWED_FIELDS:
                    raise TemplateError(f"Unknown placeholder: {field_name!r}")
                if format_spec or conversion:
                    raise TemplateError("Format specs and conversions are not supported")
                used_fields.append(field_name)
        except ValueError as exc:
            raise TemplateError(f"Invalid template: {exc}") from exc

        if not used_fields:
            raise TemplateError("Template must contain at least one metadata placeholder")
        object.__setattr__(self, "_used_fields", tuple(dict.fromkeys(used_fields)))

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

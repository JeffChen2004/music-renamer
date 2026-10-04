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
    """Semantic values explicitly supplied by a producer, without cleanup.

    version is a song-version label stated in the title, not inferred from
    a video label. performer is a title-stated performer, not an uploader or
    inferred vocalist. media_type is a title-stated presentation label, not
    a codec, container, MIME type, music version, or release format.
    title_artist preserves artist text from the title; it is not canonical
    artist metadata and is neither aliased nor applied to metadata.artist.
    """

    version: str | None = None
    performer: str | None = None
    media_type: str | None = None
    title_artist: str | None = None

    def __post_init__(self) -> None:
        for name in ("version", "performer", "media_type", "title_artist"):
            value = getattr(self, name)
            if value is None:
                continue
            if not isinstance(value, str):
                raise TypeError(f"{name} must be str or None")
            if not value or value.isspace():
                raise ValueError(f"{name} must not be empty or whitespace-only")
            if any(ord(character) < 32 or ord(character) == 127 for character in value):
                raise ValueError(f"{name} must not contain C0 controls or DEL")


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
    TemplateFieldDefinition("version", TemplateFieldSource.DERIVED, "version"),
    TemplateFieldDefinition("performer", TemplateFieldSource.DERIVED, "performer"),
    TemplateFieldDefinition("media_type", TemplateFieldSource.DERIVED, "media_type"),
    TemplateFieldDefinition(
        "title_artist", TemplateFieldSource.DERIVED, "title_artist"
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


@dataclass(frozen=True, slots=True)
class _RequiredFragment:
    source: str
    referenced_fields: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _OptionalSegment:
    source: str
    referenced_fields: tuple[str, ...]


_TemplateFragment = _RequiredFragment | _OptionalSegment


@dataclass(frozen=True, slots=True)
class _ParsedTemplate:
    fragments: tuple[_TemplateFragment, ...]
    used_fields: tuple[str, ...]
    has_stable_base: bool
    issues: tuple[TemplateValidationIssue, ...]


_ASCII_WHITESPACE = " \t\r\n\f\v"


def _issue(code: str, message: str) -> TemplateValidationIssue:
    return TemplateValidationIssue(code=code, message=message)


def _analyze_fragment(
    source: str,
) -> tuple[tuple[str, ...], bool, TemplateValidationIssue | None]:
    referenced_fields: list[str] = []
    has_stable_content = False
    try:
        for literal_text, field_name, format_spec, conversion in Formatter().parse(
            source
        ):
            if literal_text.strip():
                has_stable_content = True
            if field_name is None:
                continue
            if not field_name or field_name not in _ALLOWED_FIELDS:
                if "[" in field_name or "]" in field_name:
                    code = "unsupported_index_access"
                elif "." in field_name:
                    code = "unsupported_attribute_access"
                else:
                    code = "unknown_placeholder"
                return (), has_stable_content, _issue(
                    code,
                    f"Unknown placeholder: {field_name!r}",
                )
            if conversion:
                return (), has_stable_content, _issue(
                    "unsupported_conversion",
                    "Format specs and conversions are not supported",
                )
            if format_spec:
                return (), has_stable_content, _issue(
                    "unsupported_format_spec",
                    "Format specs and conversions are not supported",
                )
            referenced_fields.append(field_name)
            has_stable_content = True
    except ValueError as exc:
        return (), has_stable_content, _issue(
            "malformed_template",
            f"Invalid template: {exc}",
        )

    return (
        tuple(dict.fromkeys(referenced_fields)),
        has_stable_content,
        None,
    )


def _parse_optional_template(pattern: str) -> _ParsedTemplate:
    """Parse the private optional-segment grammar into an immutable AST."""

    raw_fragments: list[tuple[bool, str]] = []
    buffer: list[str] = []
    optional_buffer: list[str] | None = None
    index = 0

    def append_text(text: str) -> None:
        target = optional_buffer if optional_buffer is not None else buffer
        target.append(text)

    def finish_required_fragment() -> None:
        if buffer:
            raw_fragments.append((False, "".join(buffer)))
            buffer.clear()

    while index < len(pattern):
        if pattern.startswith("{{", index) or pattern.startswith("}}", index):
            append_text(pattern[index : index + 2])
            index += 2
            continue

        if not pattern.startswith("{%", index):
            append_text(pattern[index])
            index += 1
            continue

        directive_end = pattern.find("%}", index + 2)
        if directive_end < 0:
            return _ParsedTemplate(
                fragments=(),
                used_fields=(),
                has_stable_base=False,
                issues=(
                    _issue(
                        "malformed_optional_syntax",
                        "Optional directive is missing its closing '%}'",
                    ),
                ),
            )

        directive_source = pattern[index + 2 : directive_end]
        directive = directive_source.strip(_ASCII_WHITESPACE)
        if directive not in {"optional", "endoptional"}:
            return _ParsedTemplate(
                fragments=(),
                used_fields=(),
                has_stable_base=False,
                issues=(
                    _issue(
                        "malformed_optional_syntax",
                        f"Unsupported optional directive: {directive_source!r}",
                    ),
                ),
            )

        if directive == "optional":
            if optional_buffer is not None:
                return _ParsedTemplate(
                    fragments=(),
                    used_fields=(),
                    has_stable_base=False,
                    issues=(
                        _issue(
                            "nested_optional_not_supported",
                            "Nested optional segments are not supported",
                        ),
                    ),
                )
            finish_required_fragment()
            optional_buffer = []
        else:
            if optional_buffer is None:
                return _ParsedTemplate(
                    fragments=(),
                    used_fields=(),
                    has_stable_base=False,
                    issues=(
                        _issue(
                            "unexpected_optional_end",
                            "Optional closing directive has no matching opening directive",
                        ),
                    ),
                )
            raw_fragments.append((True, "".join(optional_buffer)))
            optional_buffer = None

        index = directive_end + 2

    if optional_buffer is not None:
        return _ParsedTemplate(
            fragments=(),
            used_fields=(),
            has_stable_base=False,
            issues=(
                _issue(
                    "unterminated_optional_segment",
                    "Optional segment has no closing directive",
                ),
            ),
        )
    finish_required_fragment()

    fragments: list[_TemplateFragment] = []
    used_fields: list[str] = []
    has_stable_base = False
    for is_optional, source in raw_fragments:
        referenced_fields, has_stable_content, fragment_issue = (
            _analyze_fragment(source)
        )
        if fragment_issue is not None:
            return _ParsedTemplate(
                fragments=tuple(fragments),
                used_fields=tuple(dict.fromkeys(used_fields)),
                has_stable_base=has_stable_base,
                issues=(fragment_issue,),
            )
        if is_optional and not referenced_fields:
            return _ParsedTemplate(
                fragments=tuple(fragments),
                used_fields=tuple(dict.fromkeys(used_fields)),
                has_stable_base=has_stable_base,
                issues=(
                    _issue(
                        "optional_segment_no_placeholder",
                        "Optional segment must contain at least one placeholder",
                    ),
                ),
            )

        fragment_type = _OptionalSegment if is_optional else _RequiredFragment
        fragments.append(fragment_type(source, referenced_fields))
        used_fields.extend(referenced_fields)
        if not is_optional and has_stable_content:
            has_stable_base = True

    issues: tuple[TemplateValidationIssue, ...] = ()
    if not has_stable_base:
        issues = (
            _issue(
                "optional_template_has_no_base",
                "Template must retain required content when optional segments are omitted",
            ),
        )

    return _ParsedTemplate(
        fragments=tuple(fragments),
        used_fields=tuple(dict.fromkeys(used_fields)),
        has_stable_base=has_stable_base,
        issues=issues,
    )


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

    return _validation_from_parsed(_parse_optional_template(pattern))


def _validation_from_parsed(
    parsed: _ParsedTemplate,
) -> TemplateValidationResult:
    if parsed.issues:
        issue = parsed.issues[0]
        return _invalid_result(issue.code, issue.message)
    if not parsed.used_fields:
        return _invalid_result(
            "no_placeholder",
            "Template must contain at least one metadata placeholder",
        )
    return TemplateValidationResult(
        is_valid=True,
        used_fields=parsed.used_fields,
        issues=(),
    )


def validate_filename_template(pattern: str) -> TemplateValidationResult:
    """Validate a filename template without rendering metadata."""

    return _validate_pattern(pattern)


@dataclass(frozen=True, slots=True)
class FilenameTemplate:
    pattern: str = "{artist} - {title}"
    _used_fields: tuple[str, ...] = field(init=False, repr=False)
    _parsed_template: _ParsedTemplate = field(init=False, repr=False)

    def __post_init__(self) -> None:
        parsed = _parse_optional_template(self.pattern)
        if not self.pattern.strip():
            validation = _invalid_result(
                "empty_template",
                "Template must contain at least one metadata placeholder",
            )
        else:
            validation = _validation_from_parsed(parsed)
        if not validation.is_valid:
            raise TemplateError(validation.issues[0].message)
        object.__setattr__(self, "_parsed_template", parsed)
        object.__setattr__(self, "_used_fields", validation.used_fields)

    @property
    def used_fields(self) -> tuple[str, ...]:
        return self._used_fields

    def render(self, metadata: TrackMetadata) -> str:
        return self.render_context(TemplateContext(metadata=metadata))

    def render_context(self, context: TemplateContext) -> str:
        values = _resolve_template_values(context)
        required_fields = tuple(
            dict.fromkeys(
                field
                for fragment in self._parsed_template.fragments
                if isinstance(fragment, _RequiredFragment)
                for field in fragment.referenced_fields
            )
        )
        missing = tuple(
            field for field in required_fields if values[field] in (None, "")
        )
        if missing:
            raise MissingTemplateValueError(missing)

        rendered_fragments: list[str] = []
        for fragment in self._parsed_template.fragments:
            if isinstance(fragment, _OptionalSegment) and any(
                values[field] in (None, "")
                for field in fragment.referenced_fields
            ):
                continue
            rendered_fragments.append(fragment.source.format_map(values))
        return "".join(rendered_fragments)

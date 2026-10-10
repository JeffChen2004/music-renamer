"""Pure shared naming contracts. No file IO, selection state, or activation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from enum import Enum
from unicodedata import normalize

from .normalization import (
    ArtistAliasRule, TitleCleanupRule, TitleCleanupRuleKind,
    validate_artist_alias_rules, validate_title_cleanup_rules,
)
from .templates import validate_filename_template

NAMING_LIBRARY_SCHEMA_VERSION = 1
MUSIC_RENAMER_TEMPLATE_ID = "builtin.music-renamer"
DOWNLOADER_TEMPLATE_ID = "builtin.downloader"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")


class NamingLibraryError(ValueError):
    """Stable code/field and, where applicable, authoritative validator issues."""

    def __init__(self, code: str, message: str, *, field: str | None = None,
                 issues: tuple = ()) -> None:
        self.code = code
        self.field = field
        self.issues = issues
        super().__init__(message)


def _text(value: object, field: str) -> None:
    if not isinstance(value, str) or not value or value.isspace():
        raise NamingLibraryError("invalid_text", "Expected non-blank text", field=field)


def _id(value: object, field: str) -> None:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise NamingLibraryError("invalid_template_id", "Invalid template ID", field=field)


@dataclass(frozen=True, slots=True)
class TemplateDefinition:
    id: str
    display_name: str
    template: str

    def __post_init__(self) -> None:
        _id(self.id, "id")
        _text(self.display_name, "display_name")
        if not isinstance(self.template, str):
            raise NamingLibraryError("invalid_type", "Template must be str", field="template")
        validation = validate_filename_template(self.template)
        if not validation.is_valid:
            raise NamingLibraryError("invalid_template", "Invalid template syntax",
                                     field="template", issues=validation.issues)


# Logical entries: never persisted and never taken from an external is_builtin flag.
BUILTIN_NAMING_TEMPLATES = (
    TemplateDefinition(MUSIC_RENAMER_TEMPLATE_ID, "Music Renamer", "{artist} - {title}"),
    TemplateDefinition(DOWNLOADER_TEMPLATE_ID, "Downloader", "{artist} - {title} [{youtube_id}]"),
)


@dataclass(frozen=True, slots=True)
class NamingLibrary:
    """Raw strings/order survive validation; normalizers still own NFC execution.

    revision starts at 0 and is a non-bool integer in [0, 2**63-1]. Pure edits
    preserve it. A future persistence owner must assign the committed revision.
    templates contains custom entries only; built-ins are logical catalog entries.
    """

    schema_version: int = NAMING_LIBRARY_SCHEMA_VERSION
    revision: int = 0
    artist_aliases: tuple[ArtistAliasRule, ...] = ()
    title_cleanup_rules: tuple[TitleCleanupRule, ...] = ()
    templates: tuple[TemplateDefinition, ...] = ()
    default_template_id: str = MUSIC_RENAMER_TEMPLATE_ID

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != NAMING_LIBRARY_SCHEMA_VERSION:
            raise NamingLibraryError("unsupported_schema_version", "Expected schema v1", field="schema_version")
        if type(self.revision) is not int or not 0 <= self.revision <= 2**63 - 1:
            raise NamingLibraryError("invalid_revision", "Revision outside supported range", field="revision")
        for field, cls in (("artist_aliases", ArtistAliasRule),
                           ("title_cleanup_rules", TitleCleanupRule),
                           ("templates", TemplateDefinition)):
            values = getattr(self, field)
            if not isinstance(values, tuple) or any(not isinstance(item, cls) for item in values):
                raise NamingLibraryError("invalid_type", "Expected immutable typed tuple", field=field)
        for index, rule in enumerate(self.artist_aliases):
            _text(rule.source, f"artist_aliases[{index}].source")
            _text(rule.target, f"artist_aliases[{index}].target")
        for index, rule in enumerate(self.title_cleanup_rules):
            if not isinstance(rule.kind, TitleCleanupRuleKind) or not isinstance(rule.text, str):
                raise NamingLibraryError("invalid_type", "Invalid cleanup rule", field=f"title_cleanup_rules[{index}]")
        for field, result in (
            ("artist_aliases", validate_artist_alias_rules(self.artist_aliases)),
            ("title_cleanup_rules", validate_title_cleanup_rules(self.title_cleanup_rules)),
        ):
            if not result.is_valid:
                raise NamingLibraryError(f"invalid_{field}", "Invalid naming rules",
                                         field=field, issues=result.issues)
        ids = {item.id for item in BUILTIN_NAMING_TEMPLATES}
        names = {normalize("NFC", item.display_name).casefold() for item in BUILTIN_NAMING_TEMPLATES}
        for item in self.templates:
            if item.id.startswith("builtin."):
                raise NamingLibraryError("protected_template", "Reserved built-in namespace", field="templates")
            if item.id in ids:
                raise NamingLibraryError("duplicate_template_id", "Duplicate ID", field="templates")
            key = normalize("NFC", item.display_name).casefold()
            if key in names:
                raise NamingLibraryError("duplicate_template_name", "Duplicate display name", field="templates")
            ids.add(item.id)
            names.add(key)
        _id(self.default_template_id, "default_template_id")
        if self.default_template_id not in ids:
            raise NamingLibraryError("missing_template", "Default template does not exist", field="default_template_id")

    @property
    def available_templates(self) -> tuple[TemplateDefinition, ...]:
        return BUILTIN_NAMING_TEMPLATES + self.templates

    def resolve_template(self, selected_template_id: str | None = None) -> TemplateDefinition:
        """Only None explicitly chooses library default; missing IDs never fall back."""
        target = self.default_template_id if selected_template_id is None else selected_template_id
        _id(target, "selected_template_id")
        for item in self.available_templates:
            if item.id == target:
                return item
        raise NamingLibraryError("missing_template", "Selected template does not exist", field="selected_template_id")

    def add_template(self, definition: TemplateDefinition) -> NamingLibrary:
        return replace(self, templates=self.templates + (definition,))

    def edit_template(self, template_id: str, *, display_name: str | None = None,
                      template: str | None = None) -> NamingLibrary:
        item = self._custom(template_id)
        updated = replace(item,
                          display_name=item.display_name if display_name is None else display_name,
                          template=item.template if template is None else template)
        return replace(self, templates=tuple(updated if entry.id == template_id else entry for entry in self.templates))

    def delete_template(self, template_id: str, *, replacement_default_id: str | None = None) -> NamingLibrary:
        """Callers own external selections; default deletion needs explicit replacement."""
        self._custom(template_id)
        if template_id == self.default_template_id and replacement_default_id is None:
            raise NamingLibraryError("default_replacement_required", "Choose a replacement default")
        if replacement_default_id is not None and template_id != self.default_template_id:
            raise NamingLibraryError("unexpected_default_replacement", "Only default deletion accepts a replacement")
        return replace(self, templates=tuple(item for item in self.templates if item.id != template_id),
                       default_template_id=self.default_template_id if replacement_default_id is None else replacement_default_id)

    def copy_template(self, template_id: str, *, new_id: str, display_name: str) -> NamingLibrary:
        _id(template_id, "template_id")
        source = self.resolve_template(template_id)
        return self.add_template(TemplateDefinition(new_id, display_name, source.template))

    def _custom(self, template_id: str) -> TemplateDefinition:
        _id(template_id, "template_id")
        item = self.resolve_template(template_id)
        if item.id.startswith("builtin."):
            raise NamingLibraryError("protected_template", "Built-ins cannot be edited/deleted")
        return item


def _keys(value: object, expected: set[str], field: str) -> dict:
    if not isinstance(value, dict):
        raise NamingLibraryError("invalid_type", "Expected object", field=field)
    if set(value) != expected:
        raise NamingLibraryError("invalid_fields", "Missing or unknown fields", field=field)
    return value


def _array(value: object, field: str) -> list:
    if not isinstance(value, list):
        raise NamingLibraryError("invalid_type", "Expected array", field=field)
    return value


def _pairs(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise NamingLibraryError("duplicate_json_key", "Duplicate JSON object key", field=key)
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise NamingLibraryError("malformed_json", f"Non-JSON constant: {value}")


def _document(text: str) -> dict:
    if not isinstance(text, str):
        raise NamingLibraryError("invalid_type", "JSON input must be str")
    try:
        value = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except (ValueError, RecursionError) as error:
        if isinstance(error, NamingLibraryError):
            raise
        raise NamingLibraryError("malformed_json", "Invalid JSON") from error
    if not isinstance(value, dict):
        raise NamingLibraryError("invalid_type", "Root must be object")
    return value


def _rules(document: dict, cleanup_key: str = "kind") -> tuple[tuple[ArtistAliasRule, ...], tuple[TitleCleanupRule, ...]]:
    aliases = []
    for index, item in enumerate(_array(document["artist_aliases"], "artist_aliases")):
        item = _keys(item, {"source", "target"}, f"artist_aliases[{index}]")
        aliases.append(ArtistAliasRule(item["source"], item["target"]))
    cleanup = []
    for index, item in enumerate(_array(document.get("title_cleanup_rules", []), "title_cleanup_rules")):
        item = _keys(item, {cleanup_key, "text"}, f"title_cleanup_rules[{index}]")
        if not isinstance(item[cleanup_key], str):
            raise NamingLibraryError("invalid_type", "Cleanup kind must be str", field=f"title_cleanup_rules[{index}]")
        try:
            kind = TitleCleanupRuleKind(item[cleanup_key])
        except ValueError as error:
            raise NamingLibraryError("unknown_cleanup_kind", "Unknown cleanup kind", field=f"title_cleanup_rules[{index}]") from error
        cleanup.append(TitleCleanupRule(kind, item["text"]))
    return tuple(aliases), tuple(cleanup)


def parse_naming_library(text: str) -> NamingLibrary:
    document = _document(text)
    _keys(document, {"schema_version", "revision", "artist_aliases", "title_cleanup_rules", "templates", "default_template_id"}, "library")
    definitions = []
    for index, item in enumerate(_array(document["templates"], "templates")):
        item = _keys(item, {"id", "display_name", "template"}, f"templates[{index}]")
        definitions.append(TemplateDefinition(**item))
    aliases, cleanup = _rules(document)
    return NamingLibrary(document["schema_version"], document["revision"], aliases, cleanup,
                         tuple(definitions), document["default_template_id"])


def serialize_naming_library(library: NamingLibrary) -> str:
    if not isinstance(library, NamingLibrary):
        raise NamingLibraryError("invalid_type", "Expected NamingLibrary")
    document = {
        "schema_version": library.schema_version, "revision": library.revision,
        "artist_aliases": [{"source": item.source, "target": item.target} for item in library.artist_aliases],
        "title_cleanup_rules": [{"kind": item.kind.value, "text": item.text} for item in library.title_cleanup_rules],
        "templates": [{"id": item.id, "display_name": item.display_name, "template": item.template} for item in library.templates],
        "default_template_id": library.default_template_id,
    }
    return json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


class LegacyNamingSource(Enum):
    DOWNLOADER = "downloader"
    MUSIC_RENAMER = "music_renamer"


@dataclass(frozen=True, slots=True)
class LegacyNamingConversion:
    """Candidate only. Retained app-only JSON must be handled by future migration.

    It is not a replacement app settings document; no source is read or written.
    """

    library: NamingLibrary
    retained_application_json: str

    def __post_init__(self) -> None:
        if not isinstance(self.library, NamingLibrary):
            raise NamingLibraryError("invalid_type", "Expected NamingLibrary", field="library")
        if not isinstance(self.retained_application_json, str):
            raise NamingLibraryError("invalid_type", "Expected string", field="retained_application_json")


def convert_legacy_naming_settings(text: str, source: LegacyNamingSource, *,
                                   imported_template_id: str = "imported.downloader",
                                   imported_display_name: str = "Imported Downloader") -> LegacyNamingConversion:
    """Explicit single-source conversion; no merging, activation, or selection migration."""
    document = _document(text)
    version = document.get("schema_version")
    if type(version) is not int:
        raise NamingLibraryError("unsupported_schema_version", "Legacy schema version must be int")
    if source is LegacyNamingSource.DOWNLOADER:
        if version != 1:
            raise NamingLibraryError("unsupported_schema_version", "Downloader requires v1")
        _keys(document, {"schema_version", "enabled", "template", "warning_acknowledged",
                         "artist_aliases", "title_cleanup_rules", "extraction"}, "legacy")
        if type(document["enabled"]) is not bool or type(document["warning_acknowledged"]) is not bool:
            raise NamingLibraryError("invalid_type", "Integration controls must be bool")
        extraction_key = "extraction"
        aliases, cleanup = _rules(document)
        definition = TemplateDefinition(imported_template_id, imported_display_name, document["template"])
        library = NamingLibrary(artist_aliases=aliases, title_cleanup_rules=cleanup,
                                templates=(definition,), default_template_id=definition.id)
        retained_keys = ("schema_version", "enabled", "warning_acknowledged", extraction_key)
    elif source is LegacyNamingSource.MUSIC_RENAMER:
        if version not in (1, 2, 3):
            raise NamingLibraryError("unsupported_schema_version", "Renamer requires v1/v2/v3")
        keys = {"schema_version", "artist_aliases"}
        if version >= 2:
            keys.add("title_cleanup_rules")
        if version == 3:
            keys.add("extraction_rules")
        _keys(document, keys, "legacy")
        aliases, cleanup = _rules(document, "type")
        library = NamingLibrary(artist_aliases=aliases, title_cleanup_rules=cleanup)
        extraction_key = "extraction_rules" if version == 3 else None
        retained_keys = ("schema_version",) if extraction_key is None else ("schema_version", extraction_key)
    else:
        raise NamingLibraryError("invalid_legacy_source", "Expected LegacyNamingSource")
    if extraction_key is not None:
        extraction = _keys(document[extraction_key], {"artist_quoted_title", "title_slash_artist"}, extraction_key)
        if any(type(value) is not bool for value in extraction.values()):
            raise NamingLibraryError("invalid_type", "Extraction toggles must be bool", field=extraction_key)
    retained = {key: document[key] for key in retained_keys}
    return LegacyNamingConversion(library, json.dumps(retained, ensure_ascii=False, sort_keys=True, allow_nan=False))

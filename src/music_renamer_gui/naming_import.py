"""Read-only detection of the two supported naming import formats."""
from dataclasses import dataclass
import hashlib
import json

from music_renamer_core.naming_library import (
    LegacyNamingSource, NamingLibraryError, convert_legacy_naming_settings, parse_naming_library,
)
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore, NamingLibraryStoreError,
)


@dataclass(frozen=True, slots=True)
class NamingImportObservation(LoadedNamingLibrary):
    ignores_extraction: bool
    legacy_version: int | None


def _classify(text):
    # Validation is owned by the existing parsers; keys/version alone are
    # never sufficient to accept a document.
    matches, failures = [], []
    try:
        matches.append((parse_naming_library(text), False, None))
    except NamingLibraryError as error:
        failures.append(error)
    try:
        legacy = convert_legacy_naming_settings(text, LegacyNamingSource.MUSIC_RENAMER)
        retained = json.loads(legacy.retained_application_json)
        matches.append((legacy.library, "extraction_rules" in retained, retained["schema_version"]))
    except NamingLibraryError as error:
        failures.append(error)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise NamingLibraryError("ambiguous_import_format", "Multiple supported settings parsers matched")

    # Diagnostics only. Both strict parsers have already rejected this input.
    library_error, legacy_error = failures
    if library_error.code in ("malformed_json", "duplicate_json_key") or (
            library_error.code == "invalid_type" and library_error.field is None):
        raise NamingLibraryError("invalid_document", "Invalid JSON settings document") from library_error
    keys = set(json.loads(text))
    library_keys = {"revision", "templates", "default_template_id"}
    if keys & library_keys and "extraction_rules" in keys:
        raise NamingLibraryError("ambiguous_import_format", "Mixed settings schemas")
    if keys & library_keys:
        relevant_error = library_error
    elif {"schema_version", "artist_aliases"} <= keys:
        relevant_error = legacy_error
    else:
        raise NamingLibraryError("unsupported_import_format", "Unsupported settings structure") from library_error
    code = ("unsupported_import_format" if relevant_error.code == "unsupported_schema_version"
            else "invalid_document")
    raise NamingLibraryError(code, "Source settings failed schema validation") from relevant_error


class NamingImportReader:
    """Reuse the Store's read-only path and Windows file-identity checks."""

    def __init__(self, path):
        self._store = NamingLibraryStore(path)

    def load(self):
        store = self._store
        try:
            api = store._windows()
            with store._location(api) as path:
                try:
                    with api.opened(path, access=0x80000000, share=5) as handle:
                        canonical = api.inspect(handle, path)
                        raw = api.read(handle)
                except FileNotFoundError:
                    return MissingNamingLibrary(path)
        except OSError as error:
            raise store._io_error(error, "load") from error

        try:
            library, ignores_extraction, legacy_version = _classify(raw.decode("utf-8"))
        except UnicodeError as error:
            raise NamingLibraryStoreError("invalid_document", "load", path, cause=error) from error
        except NamingLibraryError as error:
            raise NamingLibraryStoreError(error.code, "load", path, cause=error) from error
        token = LibraryToken(canonical, library.revision, hashlib.sha256(raw).hexdigest())
        return NamingImportObservation(library, token, ignores_extraction, legacy_version)

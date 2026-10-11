"""App-local selection contract; explicit Windows IO, no GUI activation.

Only filesystem primitives of the Core store are reused. Binding documents and
tokens are independent of NamingLibrary models and revisions.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from music_renamer_core.naming_library import NamingLibraryError, _id
from music_renamer_core.naming_library_store import NamingLibraryStore, NamingLibraryStoreError

BINDING_SCHEMA_VERSION = 1


class NamingBindingError(ValueError):
    """Stable code/operation/path; cause preserves domain or OS failure."""

    def __init__(self, code: str, operation: str, path: Path | None = None,
                 *, cause: Exception | None = None) -> None:
        self.code, self.operation, self.path, self.cause = code, operation, path, cause
        super().__init__(f"{operation}: {code} ({path})")


class NamingMode(Enum):
    LEGACY_LOCAL = "legacy_local"
    SHARED = "shared"


@dataclass(frozen=True, slots=True)
class NamingBinding:
    mode: NamingMode = NamingMode.LEGACY_LOCAL
    library_path: str | None = None
    selected_template_id: str | None = None
    schema_version: int = BINDING_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int:
            raise NamingBindingError("invalid_document", "validate")
        if self.schema_version != BINDING_SCHEMA_VERSION:
            raise NamingBindingError("unsupported_schema", "validate")
        if not isinstance(self.mode, NamingMode):
            raise NamingBindingError("invalid_document", "validate")
        if self.mode is NamingMode.LEGACY_LOCAL:
            if self.library_path is not None or self.selected_template_id is not None:
                raise NamingBindingError("invalid_document", "validate")
        else:
            if not isinstance(self.library_path, str):
                raise NamingBindingError("invalid_document", "validate")
            try:
                # Constructor admission is pure: do not load/initialize the library.
                NamingLibraryStore(self.library_path)
                _id(self.selected_template_id, "selected_template_id")
            except (NamingLibraryStoreError, NamingLibraryError) as error:
                raise NamingBindingError("invalid_document", "validate", cause=error) from error


def _object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise NamingBindingError("invalid_document", "parse")
        result[key] = value
    return result


def parse_naming_binding(text: str) -> NamingBinding:
    if not isinstance(text, str):
        raise NamingBindingError("invalid_document", "parse")
    try:
        document = json.loads(text, object_pairs_hook=_object)
        if not isinstance(document, dict) or set(document) != {
                "schema_version", "mode", "library_path", "selected_template_id"}:
            raise NamingBindingError("invalid_document", "parse")
        return NamingBinding(NamingMode(document["mode"]), document["library_path"],
                             document["selected_template_id"], document["schema_version"])
    except (ValueError, TypeError) as error:
        if isinstance(error, NamingBindingError):
            raise
        raise NamingBindingError("invalid_document", "parse", cause=error) from error


def serialize_naming_binding(binding: NamingBinding) -> str:
    if not isinstance(binding, NamingBinding):
        raise NamingBindingError("invalid_document", "validate")
    return json.dumps({"schema_version": binding.schema_version, "mode": binding.mode.value,
                       "library_path": binding.library_path,
                       "selected_template_id": binding.selected_template_id},
                      ensure_ascii=False, indent=2) + "\n"


@dataclass(frozen=True, slots=True)
class BindingToken:
    path: Path
    sha256: str

    def __post_init__(self) -> None:
        if (not isinstance(self.path, Path) or not self.path.is_absolute()
                or not isinstance(self.sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", self.sha256) is None):
            raise NamingBindingError("invalid_document", "token")


@dataclass(frozen=True, slots=True)
class LoadedNamingBinding:
    binding: NamingBinding
    token: BindingToken

    def __post_init__(self) -> None:
        if not isinstance(self.binding, NamingBinding) or not isinstance(self.token, BindingToken):
            raise NamingBindingError("invalid_document", "validate")


@dataclass(frozen=True, slots=True)
class MissingNamingBinding:
    path: Path

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path) or not self.path.is_absolute():
            raise NamingBindingError("invalid_document", "validate")


def default_naming_binding_path() -> Path:
    root = os.environ.get("APPDATA")
    if not root or not Path(root).is_absolute():
        raise NamingBindingError("path_unavailable", "path")
    return Path(root) / "Music Renamer" / "naming-binding.json"


class NamingBindingStore:
    """Explicit CAS writer for cooperating Windows/local-NTFS clients only.

    Save requires a loaded token or explicit Missing observation. No library IO,
    migration, GUI state changes or ACID/crash recovery guarantees are provided.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        try:
            self._files = NamingLibraryStore(default_naming_binding_path() if path is None else path)
        except NamingLibraryStoreError as error:
            raise NamingBindingError(error.code, error.operation, error.path, cause=error) from error
        self.path = self._files.path

    def _read(self, api, path: Path) -> LoadedNamingBinding | MissingNamingBinding:
        try:
            with api.opened(path, access=0x80000000, share=5) as handle:
                canonical = api.inspect(handle, path)
                raw = api.read(handle)
        except FileNotFoundError:
            return MissingNamingBinding(path)
        try:
            binding = parse_naming_binding(raw.decode("utf-8"))
        except (NamingBindingError, UnicodeError) as error:
            code = "unsupported_schema" if getattr(error, "code", None) == "unsupported_schema" else "invalid_document"
            raise NamingBindingError(code, "load", path, cause=error) from error
        return LoadedNamingBinding(binding, BindingToken(canonical, hashlib.sha256(raw).hexdigest()))

    def _failure(self, error: Exception, operation: str) -> NamingBindingError:
        if isinstance(error, OSError):
            error = self._files._io_error(error, operation)
        return NamingBindingError(error.code, error.operation, error.path, cause=error)

    def load(self) -> LoadedNamingBinding | MissingNamingBinding:
        try:
            api = self._files._windows()
            with self._files._location(api) as path:
                return self._read(api, path)
        except (NamingLibraryStoreError, OSError) as error:
            raise self._failure(error, "load") from error

    def save(self, candidate: NamingBinding, expected_token: BindingToken | MissingNamingBinding,
             *, timeout: float = 5.0,
             cancel: Callable[[], bool] | None = None) -> LoadedNamingBinding:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("timeout must be finite and non-negative")
        if cancel is not None and not callable(cancel):
            raise TypeError("cancel must be callable")
        if not isinstance(expected_token, (BindingToken, MissingNamingBinding)):
            raise NamingBindingError("invalid_document", "token", self.path)
        try:
            raw = serialize_naming_binding(candidate).encode("utf-8")
            parse_naming_binding(raw.decode("utf-8"))
        except UnicodeError as error:
            raise NamingBindingError("invalid_document", "validate", self.path, cause=error) from error
        creating = isinstance(expected_token, MissingNamingBinding)
        try:
            self._files._cancelled(cancel, "save", self.path)
            api = self._files._windows()
            with self._files._location(api, create=creating) as path:
                if os.path.normcase(str(expected_token.path)) != os.path.normcase(str(path)):
                    raise NamingBindingError("stale_binding", "save", path)
                if not creating and not path.parent.is_dir():
                    raise NamingBindingError("missing", "save", path)
                with self._files._lock(api, path, timeout, cancel):
                    if creating:
                        # Existing corrupt documents are not eligible for overwrite.
                        try:
                            with api.opened(path):
                                pass
                        except FileNotFoundError:
                            current = MissingNamingBinding(path)
                        else:
                            raise NamingBindingError("already_exists", "save", path)
                    else:
                        current = self._read(api, path)
                        if isinstance(current, MissingNamingBinding):
                            raise NamingBindingError("missing", "save", path)
                        if current.token != expected_token:
                            raise NamingBindingError("stale_binding", "save", path)
                    try:
                        self._files._publish(path, raw, initialize=creating, cancel=cancel)
                    except OSError as error:
                        if creating and isinstance(error, FileExistsError):
                            raise NamingBindingError("already_exists", "save", path, cause=error) from error
                        try:
                            observed = self._read(api, path)
                        except Exception as verification_error:
                            raise NamingBindingError("commit_outcome_unknown", "publish", path,
                                                     cause=verification_error) from error
                        if observed != current:
                            raise NamingBindingError("commit_outcome_unknown", "publish", path, cause=error) from error
                        raise
                    try:
                        committed = self._read(api, path)
                        if (not isinstance(committed, LoadedNamingBinding)
                                or committed.token.sha256 != hashlib.sha256(raw).hexdigest()):
                            raise ValueError("Published bytes cannot be confirmed")
                    except Exception as error:
                        raise NamingBindingError("commit_outcome_unknown", "verify", path, cause=error) from error
                    return committed
        except (NamingLibraryStoreError, OSError) as error:
            raise self._failure(error, "save") from error

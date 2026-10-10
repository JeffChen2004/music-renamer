"""Explicit Windows/local-NTFS persistence; no activation or media operations.

The sidecar serializes cooperating writers. Replacement is not a durable ACID
transaction, and non-cooperating writes are outside the concurrency guarantee.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterator

from .naming_library import (
    NamingLibrary, NamingLibraryError, parse_naming_library, serialize_naming_library,
)


class NamingLibraryStoreError(Exception):
    """Stable code, operation/path and optional original contract/IO cause.

    commit_outcome_unknown means publication may have happened; callers must
    reload rather than retry with the old token or restore old settings.
    """

    def __init__(self, code: str, operation: str, path: Path, *, cause: Exception | None = None) -> None:
        self.code, self.operation, self.path, self.cause = code, operation, path, cause
        super().__init__(f"{operation}: {code} ({path})")


@dataclass(frozen=True, slots=True)
class LibraryToken:
    path: Path
    revision: int
    sha256: str

    def __post_init__(self) -> None:
        if (not isinstance(self.path, Path) or not self.path.is_absolute()
                or type(self.revision) is not int or not 0 <= self.revision < 2**63
                or not isinstance(self.sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", self.sha256) is None):
            raise ValueError("Invalid LibraryToken")


@dataclass(frozen=True, slots=True)
class LoadedNamingLibrary:
    library: NamingLibrary
    token: LibraryToken

    def __post_init__(self) -> None:
        if (not isinstance(self.library, NamingLibrary) or not isinstance(self.token, LibraryToken)
                or self.library.revision != self.token.revision):
            raise ValueError("Invalid LoadedNamingLibrary")


@dataclass(frozen=True, slots=True)
class MissingNamingLibrary:
    path: Path

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path) or not self.path.is_absolute():
            raise ValueError("MissingNamingLibrary requires an absolute Path")


def default_naming_library_path() -> Path:
    root = os.environ.get("APPDATA")
    if not root or not Path(root).is_absolute():
        raise NamingLibraryStoreError("path_unavailable", "path", Path("."))
    return Path(root) / "Music Naming" / "naming-settings.json"


class _Windows:
    """Lazy stdlib-only bindings. Handles are synchronous and non-inheritable."""

    def __init__(self) -> None:
        import ctypes as c
        from ctypes import wintypes as w

        self.c = c
        self.dll = c.WinDLL("kernel32", use_last_error=True)

        class Overlapped(c.Structure):
            _fields_ = [("Internal", c.c_size_t), ("InternalHigh", c.c_size_t),
                        ("Offset", w.DWORD), ("OffsetHigh", w.DWORD), ("hEvent", w.HANDLE)]

        class Information(c.Structure):
            _fields_ = [("attributes", w.DWORD), ("created", w.FILETIME),
                        ("accessed", w.FILETIME), ("written", w.FILETIME),
                        ("volume", w.DWORD), ("size_high", w.DWORD), ("size_low", w.DWORD),
                        ("links", w.DWORD), ("index_high", w.DWORD), ("index_low", w.DWORD)]

        self.overlapped, self.information = Overlapped, Information
        signatures = {
            "CreateFileW": (w.HANDLE, [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]),
            "CloseHandle": (w.BOOL, [w.HANDLE]),
            "GetFileInformationByHandle": (w.BOOL, [w.HANDLE, c.POINTER(Information)]),
            "GetFileInformationByHandleEx": (w.BOOL, [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]),
            "GetFinalPathNameByHandleW": (w.DWORD, [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD]),
            "GetDriveTypeW": (w.UINT, [w.LPCWSTR]),
            "GetVolumeInformationW": (w.BOOL, [w.LPCWSTR, w.LPWSTR, w.DWORD, c.c_void_p,
                                               c.c_void_p, c.c_void_p, w.LPWSTR, w.DWORD]),
            "LockFileEx": (w.BOOL, [w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.DWORD, c.POINTER(Overlapped)]),
            "UnlockFileEx": (w.BOOL, [w.HANDLE, w.DWORD, w.DWORD, w.DWORD, c.POINTER(Overlapped)]),
            "ReadFile": (w.BOOL, [w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.c_void_p]),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(self.dll, name)
            function.restype, function.argtypes = result, arguments

    def check(self, result: object) -> None:
        if not result:
            raise self.c.WinError(self.c.get_last_error())

    @contextmanager
    def opened(self, path: Path, *, access: int = 0, share: int = 3, disposition: int = 3) -> Iterator[int]:
        # OPEN_REPARSE_POINT + BACKUP_SEMANTICS: inspect, never follow reparse entries.
        handle = self.dll.CreateFileW(str(path), access, share, None, disposition, 0x02200000, None)
        if handle == self.c.c_void_p(-1).value:
            raise self.c.WinError(self.c.get_last_error())
        try:
            yield handle
        finally:
            self.dll.CloseHandle(handle)  # Closing also releases outstanding locks.

    def inspect(self, handle: int, path: Path, *, directory: bool = False) -> Path:
        info = self.information()
        self.check(self.dll.GetFileInformationByHandle(handle, self.c.byref(info)))
        if (info.attributes & 0x400 or bool(info.attributes & 0x10) != directory
                or (not directory and info.links != 1)):
            raise NamingLibraryStoreError("unsupported_path", "path", path)
        if directory:
            flag = self.c.c_ulong()
            # FILE_CASE_SENSITIVE_INFO. Reject unverified/case-sensitive directories.
            self.check(self.dll.GetFileInformationByHandleEx(handle, 23, self.c.byref(flag), 4))
            if flag.value & 1:
                raise NamingLibraryStoreError("unsupported_path", "path", path)
        buffer = self.c.create_unicode_buffer(32768)
        count = self.dll.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        self.check(count)
        if count >= len(buffer):
            raise NamingLibraryStoreError("unsupported_path", "path", path)
        final = buffer.value
        if not final.startswith("\\\\?\\") or final.startswith("\\\\?\\UNC\\"):
            raise NamingLibraryStoreError("unsupported_path", "path", path)
        final_path = Path(final[4:])
        if os.path.normcase(str(final_path)) != os.path.normcase(str(path)):
            # Reject short names, SUBST and other aliases rather than split the lock namespace.
            raise NamingLibraryStoreError("unsupported_path", "path", path)
        return final_path

    def filesystem(self, root: Path) -> None:
        drive_type = self.dll.GetDriveTypeW(str(root))
        if drive_type in (0, 1):
            raise NamingLibraryStoreError("path_unavailable", "path", root)
        if drive_type != 3:  # DRIVE_FIXED
            raise NamingLibraryStoreError("unsupported_filesystem", "path", root)
        name = self.c.create_unicode_buffer(64)
        self.check(self.dll.GetVolumeInformationW(str(root), None, 0, None, None, None, name, len(name)))
        if name.value.upper() != "NTFS":
            raise NamingLibraryStoreError("unsupported_filesystem", "path", root)

    def read(self, handle: int) -> bytes:
        from ctypes import wintypes as w
        parts = []
        buffer, count = self.c.create_string_buffer(65536), w.DWORD()
        while True:
            self.check(self.dll.ReadFile(handle, buffer, len(buffer), self.c.byref(count), None))
            if not count.value:
                return b"".join(parts)
            parts.append(buffer.raw[:count.value])


class NamingLibraryStore:
    """Explicit IO only; accepts local absolute paths, no automatic initialization.

    Alias/reparse/hardlink/case-sensitive paths are rejected. Private trusted
    directories are required: uncooperative edits/hostile directory mutation,
    custom ACL preservation, network shares and power-loss recovery are excluded.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = default_naming_library_path() if path is None else Path(path)
        if (not self.path.is_absolute() or self.path.drive.startswith("\\\\")
                or not self.path.name or any(
                    part in {".."} or part.endswith((" ", ".")) or ":" in part
                    or any(character in part for character in '<>"|?*')
                    or any(ord(character) < 32 for character in part)
                    or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part)
                    for part in self.path.parts[1:])):
            raise NamingLibraryStoreError("unsupported_path", "path", self.path)

    def _windows(self) -> _Windows:
        if os.name != "nt":
            raise NamingLibraryStoreError("unsupported_platform", "path", self.path)
        return _Windows()

    def _io_error(self, error: OSError, operation: str) -> NamingLibraryStoreError:
        code = "busy" if getattr(error, "winerror", None) in (32, 33) else (
            "permission_denied" if isinstance(error, PermissionError) else "io_error")
        return NamingLibraryStoreError(code, operation, self.path, cause=error)

    @contextmanager
    def _location(self, api: _Windows, *, create: bool = False) -> Iterator[Path]:
        # Pin existing ancestors without delete sharing. No mkdir outside initialize.
        with ExitStack() as stack:
            current = Path(self.path.anchor)
            api.filesystem(current)
            missing = False
            for part in (None, *self.path.parts[1:-1]):
                if part is not None:
                    current /= part
                if not missing:
                    try:
                        handle = stack.enter_context(api.opened(current))
                    except FileNotFoundError:
                        if create:
                            current.mkdir(exist_ok=True)
                            handle = stack.enter_context(api.opened(current))
                        else:
                            missing = True
                    if not missing:
                        current = api.inspect(handle, current, directory=True)
            yield current / self.path.name

    def _read(self, api: _Windows, path: Path) -> LoadedNamingLibrary | MissingNamingLibrary:
        try:
            # READ + DELETE sharing allows atomic replacement but not in-place writes.
            with api.opened(path, access=0x80000000, share=5) as handle:
                canonical = api.inspect(handle, path)
                raw = api.read(handle)
        except FileNotFoundError:
            return MissingNamingLibrary(path)
        try:
            library = parse_naming_library(raw.decode("utf-8"))
        except (NamingLibraryError, UnicodeError) as error:
            code = "unsupported_schema" if getattr(error, "code", None) == "unsupported_schema_version" else "invalid_document"
            raise NamingLibraryStoreError(code, "load", path, cause=error) from error
        return LoadedNamingLibrary(library, LibraryToken(canonical, library.revision, hashlib.sha256(raw).hexdigest()))

    def load(self) -> LoadedNamingLibrary | MissingNamingLibrary:
        try:
            api = self._windows()
            with self._location(api) as path:
                return self._read(api, path)
        except OSError as error:
            raise self._io_error(error, "load") from error

    @staticmethod
    def _cancelled(cancel: Callable[[], bool] | None, operation: str, path: Path) -> None:
        if cancel is not None and cancel():
            raise NamingLibraryStoreError("cancelled_before_commit", operation, path)

    @contextmanager
    def _lock(self, api: _Windows, path: Path, timeout: float,
              cancel: Callable[[], bool] | None) -> Iterator[None]:
        deadline = time.monotonic() + timeout
        with api.opened(path.with_name(path.name + ".lock"), access=0xC0000000, disposition=4) as handle:
            api.inspect(handle, path.with_name(path.name + ".lock"))
            overlapped = api.overlapped()
            first_attempt = True
            while True:
                self._cancelled(cancel, "lock", path)
                if not first_attempt and time.monotonic() >= deadline:
                    raise NamingLibraryStoreError("lock_timeout", "lock", path)
                first_attempt = False
                if api.dll.LockFileEx(handle, 3, 0, 1, 0, api.c.byref(overlapped)):
                    break
                error = api.c.get_last_error()
                if error != 33:  # ERROR_LOCK_VIOLATION only
                    raise api.c.WinError(error)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise NamingLibraryStoreError("lock_timeout", "lock", path)
                time.sleep(min(0.01, remaining))
            try:
                yield
            finally:
                # CloseHandle in opened() is the final release even if Unlock fails.
                api.dll.UnlockFileEx(handle, 0, 1, 0, api.c.byref(overlapped))

    def _candidate(self, candidate: NamingLibrary, revision: int) -> NamingLibrary:
        try:
            if not isinstance(candidate, NamingLibrary) or candidate.revision != revision:
                raise NamingLibraryError("invalid_revision", "Candidate must retain loaded revision")
            return parse_naming_library(serialize_naming_library(candidate))
        except NamingLibraryError as error:
            raise NamingLibraryStoreError("invalid_document", "validate", self.path, cause=error) from error

    def _publish(self, path: Path, raw: bytes, *, initialize: bool,
                 cancel: Callable[[], bool] | None) -> None:
        temporary: Path | None = None
        try:
            descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=".naming-library-", suffix=".tmp")
            temporary = Path(name)
            try:
                file = os.fdopen(descriptor, "wb")
            except Exception:
                os.close(descriptor)
                raise
            with file:
                file.write(raw)
                file.flush()
                os.fsync(file.fileno())
            self._cancelled(cancel, "publish", path)
            if initialize:
                os.rename(temporary, path)  # Windows no-replace, never a POSIX fallback.
            else:
                os.replace(temporary, path)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass  # Never restore a leftover temp; cleanup is best-effort.

    def _write(self, candidate: NamingLibrary, token: LibraryToken | None, *, initialize: bool,
               timeout: float, cancel: Callable[[], bool] | None) -> LoadedNamingLibrary:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("timeout must be finite and non-negative")
        if cancel is not None and not callable(cancel):
            raise TypeError("cancel must be callable")
        self._cancelled(cancel, "initialize" if initialize else "save", self.path)
        try:
            api = self._windows()
            with self._location(api, create=initialize) as path:
                if not initialize and not path.parent.is_dir():
                    raise NamingLibraryStoreError("missing", "save", path)
                with self._lock(api, path, timeout, cancel):
                    if initialize:
                        try:
                            with api.opened(path):
                                pass
                        except FileNotFoundError:
                            current = MissingNamingLibrary(path)
                        else:
                            raise NamingLibraryStoreError("already_exists", "initialize", path)
                        updated = self._candidate(candidate, 0)
                    else:
                        current = self._read(api, path)
                        if isinstance(current, MissingNamingLibrary):
                            raise NamingLibraryStoreError("missing", "save", path)
                        if not isinstance(token, LibraryToken) or token != current.token:
                            raise NamingLibraryStoreError("stale_save", "save", path)
                        updated = self._candidate(candidate, token.revision)
                        if current.library.revision == 2**63 - 1:
                            raise NamingLibraryStoreError("revision_overflow", "save", path)
                        updated = replace(updated, revision=current.library.revision + 1)
                    try:
                        raw = serialize_naming_library(updated).encode("utf-8")
                    except UnicodeError as error:
                        raise NamingLibraryStoreError("invalid_document", "validate", path, cause=error) from error
                    try:
                        self._publish(path, raw, initialize=initialize, cancel=cancel)
                    except OSError as error:
                        if initialize and isinstance(error, FileExistsError):
                            raise NamingLibraryStoreError("already_exists", "initialize", path, cause=error) from error
                        # An IO error must not imply "not committed" without evidence.
                        try:
                            observed = self._read(api, path)
                        except Exception as verification_error:
                            raise NamingLibraryStoreError("commit_outcome_unknown", "publish", path,
                                                          cause=verification_error) from error
                        if observed != current:
                            raise NamingLibraryStoreError("commit_outcome_unknown", "publish", path, cause=error) from error
                        raise
                    # Publication has completed. Cancellation can no longer claim no commit.
                    try:
                        committed = self._read(api, path)
                        if (not isinstance(committed, LoadedNamingLibrary)
                                or committed.token.sha256 != hashlib.sha256(raw).hexdigest()):
                            raise ValueError("Published bytes cannot be confirmed")
                    except Exception as error:
                        raise NamingLibraryStoreError("commit_outcome_unknown", "verify", path, cause=error) from error
                    return committed
        except OSError as error:
            raise self._io_error(error, "initialize" if initialize else "save") from error

    def initialize(self, candidate: NamingLibrary, *, timeout: float = 5.0,
                   cancel: Callable[[], bool] | None = None) -> LoadedNamingLibrary:
        return self._write(candidate, None, initialize=True, timeout=timeout, cancel=cancel)

    def save(self, candidate: NamingLibrary, expected_token: LibraryToken, *, timeout: float = 5.0,
             cancel: Callable[[], bool] | None = None) -> LoadedNamingLibrary:
        return self._write(candidate, expected_token, initialize=False, timeout=timeout, cancel=cancel)

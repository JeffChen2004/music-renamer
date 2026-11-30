"""Publish a standalone Library v1 backup without modifying either Store."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import ctypes as c
from ctypes import wintypes as w
from dataclasses import replace
import logging
import os
import sys
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, Signal

from music_renamer_core.naming_library import (
    NamingLibrary, parse_naming_library, serialize_naming_library,
)

from music_renamer_core.naming_library_store import NamingLibraryStoreError, _Windows


class NamingExportError(Exception):
    """A user-facing export diagnostic."""


class _UnicodeString(c.Structure):
    _fields_ = [("length", w.USHORT), ("maximum", w.USHORT), ("buffer", c.c_void_p)]


class _ObjectAttributes(c.Structure):
    _fields_ = [("length", w.ULONG), ("root", w.HANDLE), ("name", c.POINTER(_UnicodeString)),
                ("flags", w.ULONG), ("security", c.c_void_p), ("qos", c.c_void_p)]


class _IOStatus(c.Structure):
    _fields_ = [("status", c.c_void_p), ("information", c.c_size_t)]


class _RenameInformation(c.Structure):
    _fields_ = [("replace", w.ULONG), ("root", w.HANDLE), ("length", w.ULONG), ("name", w.WCHAR)]


class _ExportWindows(_Windows):
    """Single-component NT opens and same-directory rename by file handle."""

    def __init__(self):
        super().__init__()
        self.nt = c.WinDLL("ntdll")
        self.nt.NtCreateFile.argtypes = (
            c.POINTER(w.HANDLE), w.DWORD, c.POINTER(_ObjectAttributes), c.POINTER(_IOStatus),
            c.c_void_p, w.ULONG, w.ULONG, w.ULONG, w.ULONG, c.c_void_p, w.ULONG,
        )
        self.nt.NtCreateFile.restype = w.LONG
        self.nt.NtSetInformationFile.argtypes = (
            w.HANDLE, c.POINTER(_IOStatus), c.c_void_p, w.ULONG, c.c_int,
        )
        self.nt.NtSetInformationFile.restype = w.LONG
        self.nt.RtlNtStatusToDosError.argtypes = (w.LONG,)
        self.nt.RtlNtStatusToDosError.restype = w.ULONG

    def _check_status(self, status):
        if status < 0:
            raise c.WinError(self.nt.RtlNtStatusToDosError(status))

    def open_relative(self, directory, name, *, create=False):
        # Every caller supplies one component. FILE_OPEN_REPARSE_POINT opens
        # that entry itself instead of following it.
        encoded = name.encode("utf-16-le")
        buffer = c.create_string_buffer(encoded)
        text = _UnicodeString(len(encoded), len(encoded), c.addressof(buffer))
        attrs = _ObjectAttributes(c.sizeof(_ObjectAttributes), directory, c.pointer(text), 0x40)
        handle, io = w.HANDLE(), _IOStatus()
        # Synchronous open requires SYNCHRONIZE. Directory access also needs
        # LIST_DIRECTORY (for sharing enforcement) and READ_ATTRIBUTES.
        access = 0xC0110000 if create else 0x00100081
        options = 0x00200020 | (0x40 if create else 0x01)  # no reparse, synchronous, file or directory
        self._check_status(self.nt.NtCreateFile(
            c.byref(handle), access, c.byref(attrs), c.byref(io), None, 0x80, 1,
            2 if create else 1, options, None, 0,  # FILE_CREATE (exclusive) or FILE_OPEN
        ))
        return handle

    def publish(self, handle, name):
        # FileRenameInformation with a bare name and null RootDirectory keeps
        # the file in its current directory and refuses an existing destination.
        encoded = name.encode("utf-16-le")
        offset = _RenameInformation.name.offset
        buffer = c.create_string_buffer(max(c.sizeof(_RenameInformation), offset + len(encoded)))
        info = _RenameInformation.from_buffer(buffer)
        info.length = len(encoded)
        c.memmove(c.addressof(buffer) + offset, encoded, len(encoded))
        self._check_status(self.nt.NtSetInformationFile(
            handle, c.byref(_IOStatus()), buffer, len(buffer), 10,
        ))

    def discard(self, handle):
        delete = c.c_ubyte(1)
        self._check_status(self.nt.NtSetInformationFile(
            handle, c.byref(_IOStatus()), c.byref(delete), c.sizeof(delete), 13,
        ))


@contextmanager
def _destination(path: Path, protected_paths: tuple[Path, ...]):
    if (os.name != "nt" or not path.is_absolute() or len(path.drive) != 2
            or not path.drive[0].isascii() or not path.drive[0].isalpha()
            or path.drive[1] != ":" or path.suffix.lower() != ".json"
            or any(part == ".." or part.endswith((".", " ")) or ":" in part
                   or Path(part).is_reserved() for part in path.parts[1:])):
        raise NamingExportError("請選擇本機磁碟上的有效 JSON 檔名。")

    api = _ExportWindows()
    root = Path(path.anchor)
    with ExitStack() as pins:
        directory = pins.enter_context(api.opened(root, access=1, share=1))
        canonical = api.inspect(directory, root, directory=True)
        # Check the volume obtained from the opened root, not a new lookup of
        # the selected drive letter. All remaining opens are handle-relative.
        buffer = c.create_unicode_buffer(32768)
        length = api.dll.GetFinalPathNameByHandleW(directory, buffer, len(buffer), 1)
        api.check(length)
        volume = Path(buffer.value)
        if length >= len(buffer) or not volume.is_absolute() or volume != Path(volume.anchor):
            raise NamingExportError("無法確認目的磁碟，請選擇一般的本機 NTFS 資料夾。")
        api.filesystem(volume)
        for part in path.parts[1:-1]:
            directory = api.open_relative(directory, part)
            pins.callback(api.dll.CloseHandle, directory)
            canonical = api.inspect(directory, canonical / part, directory=True)

        chosen = canonical / path.name
        if any(chosen == protected.resolve() for protected in protected_paths):
            raise NamingExportError("此位置用於保存應用程式設定。請另選檔名或資料夾。")
        yield directory, chosen, api


def _read_published(stream, chosen, api, handle):
    api.inspect(handle, chosen)
    stream.seek(0)
    return stream.read()


def _publish(directory, chosen, api, payload):
    import msvcrt

    handle = api.open_relative(directory, f".naming-export-{uuid4().hex}.tmp", create=True)
    published = False
    descriptor = None
    stream = None
    try:
        descriptor = msvcrt.open_osfhandle(handle.value, os.O_BINARY | os.O_RDWR)
        stream = os.fdopen(descriptor, "w+b")
        if stream.write(payload) != len(payload):
            raise OSError("Incomplete backup write")
        stream.flush()
        os.fsync(stream.fileno())
        api.publish(handle, chosen.name)
        published = True
        if _read_published(stream, chosen, api, handle) != payload:
            raise OSError("Backup readback mismatch")
    except (OSError, NamingLibraryStoreError) as exc:
        if published:
            raise NamingExportError("備份檔已發布，但無法確認內容。請檢查目的檔，再決定是否另存。") from exc
        raise
    finally:
        if not published:
            try:
                api.discard(handle)
            except OSError:
                logging.getLogger(__name__).exception("Could not clean up unpublished naming backup")
        in_error = sys.exc_info()[0] is not None
        try:
            if stream is not None:
                stream.close()
            elif descriptor is not None:
                os.close(descriptor)
            else:
                api.check(api.dll.CloseHandle(handle))
        except OSError:
            if not in_error:
                raise
            logging.getLogger(__name__).exception("Could not close naming backup after failure")


def write_naming_export(library: NamingLibrary, path: Path, protected_paths: tuple[Path, ...]) -> None:
    """Validate the bytes before publishing and verify the published file."""
    try:
        portable = replace(library, revision=0)
        document = serialize_naming_library(portable)
        if parse_naming_library(document) != portable:
            raise ValueError("Library v1 round-trip mismatch")
        payload = document.encode("utf-8")
    except (ValueError, TypeError) as exc:
        raise NamingExportError("已儲存的命名設定無法轉成有效的備份檔。") from exc

    try:
        with _destination(path, protected_paths) as (directory, chosen, api):
            _publish(directory, chosen, api, payload)
    except FileExistsError as exc:
        raise NamingExportError("檔案已存在。為保留原檔，請另選檔名。") from exc
    except NamingLibraryStoreError as exc:
        raise NamingExportError("無法確認目的資料夾。請選擇一般的本機 NTFS 資料夾。") from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise NamingExportError("無法寫入備份。請確認資料夾存在、具有寫入權限且磁碟有足夠空間。") from exc


class _ExportSignals(QObject):
    finished = Signal(object, str)


class NamingExportWorker(QRunnable):
    def __init__(self, library: NamingLibrary, path: Path, protected_paths: tuple[Path, ...], request: object):
        super().__init__()
        self.library = library
        self.path = path
        self.protected_paths = protected_paths
        self.request = request
        self.signals = _ExportSignals()

    def run(self):
        message = ""
        try:
            write_naming_export(self.library, self.path, self.protected_paths)
        except NamingExportError as exc:
            message = str(exc)
        except Exception:
            logging.getLogger(__name__).exception("Unexpected naming export failure")
            message = "無法確認備份結果。請檢查目的檔，再決定是否另存。"
        self.signals.finished.emit(self.request, message)

"""Small filesystem boundary for safe, testable filename mutation."""

from __future__ import annotations

import errno
import os
from enum import Enum
from pathlib import Path
from typing import Protocol

from .identity import capture_file_identity
from .models import FileIdentitySnapshot


class RenamePhase(str, Enum):
    STAGE = "stage"
    COMMIT = "commit"
    ROLLBACK_EVACUATE = "rollback_evacuate"
    ROLLBACK_RESTORE = "rollback_restore"
    UNDO_STAGE = "undo_stage"
    UNDO_RESTORE = "undo_restore"
    UNDO_COMPENSATE_EVACUATE = "undo_compensate_evacuate"
    UNDO_COMPENSATE_RESTORE = "undo_compensate_restore"


class FileSystem(Protocol):
    def entry_exists(self, path: Path) -> bool: ...

    def exact_entry_exists(self, path: Path) -> bool: ...

    def capture_identity(self, path: Path) -> FileIdentitySnapshot: ...

    def rename_no_replace(
        self, source: Path, destination: Path, *, phase: RenamePhase
    ) -> None: ...


class LocalFileSystem:
    """Windows no-replace rename operations used by the real executor."""

    def entry_exists(self, path: Path) -> bool:
        return os.path.lexists(path)

    def exact_entry_exists(self, path: Path) -> bool:
        if not path.parent.is_dir():
            return False
        return any(entry.name == path.name for entry in path.parent.iterdir())

    def capture_identity(self, path: Path) -> FileIdentitySnapshot:
        return capture_file_identity(path)

    def rename_no_replace(
        self, source: Path, destination: Path, *, phase: RenamePhase
    ) -> None:
        """Rename without replacement using Windows' os.rename semantics.

        Python documents that Windows raises FileExistsError when destination
        exists. The explicit check gives clearer diagnostics; the OS operation
        remains the final TOCTOU guard. Other platforms are rejected rather
        than risking POSIX os.rename replacement semantics.
        """

        del phase
        if os.name != "nt":
            raise OSError(
                "LocalFileSystem rename execution currently supports Windows only"
            )
        if self.entry_exists(destination):
            raise FileExistsError(
                errno.EEXIST,
                "Destination already exists",
                os.fspath(destination),
            )
        os.rename(source, destination)

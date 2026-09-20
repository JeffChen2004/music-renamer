"""Read-only source identity snapshots for planning and preflight."""

from __future__ import annotations

import stat
from pathlib import Path

from .models import FileIdentitySnapshot


class FileIdentityError(OSError):
    def __init__(self, code: str, message: str, path: Path) -> None:
        self.code = code
        self.path = path
        super().__init__(message)


def _optional_stat_int(
    result: object, name: str, *, zero_is_missing: bool
) -> int | None:
    value = getattr(result, name, None)
    if value is None or (zero_is_missing and value == 0):
        return None
    return int(value)


def capture_file_identity(path: str | Path) -> FileIdentitySnapshot:
    """Capture standard identity fields without following links."""

    source = Path(path)
    try:
        result = source.lstat()
    except FileNotFoundError as exc:
        raise FileIdentityError(
            "source_missing", f"Source does not exist: {source}", source
        ) from exc
    except OSError as exc:
        raise FileIdentityError(
            "source_stat_failed", f"Unable to inspect source {source}: {exc}", source
        ) from exc

    if stat.S_ISLNK(result.st_mode):
        raise FileIdentityError(
            "source_symlink", f"Symbolic links are not supported: {source}", source
        )

    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    file_attributes = getattr(result, "st_file_attributes", 0)
    if reparse_flag and file_attributes & reparse_flag:
        raise FileIdentityError(
            "source_reparse_point",
            f"Windows reparse points are not supported: {source}",
            source,
        )

    if not stat.S_ISREG(result.st_mode):
        raise FileIdentityError(
            "source_not_regular", f"Source is not a regular file: {source}", source
        )

    return FileIdentitySnapshot(
        device_id=_optional_stat_int(result, "st_dev", zero_is_missing=False),
        file_id=_optional_stat_int(result, "st_ino", zero_is_missing=True),
        size=int(result.st_size),
        mtime_ns=int(result.st_mtime_ns),
    )


def physical_identity_key(
    snapshot: FileIdentitySnapshot,
) -> tuple[int, int] | None:
    """Return a hard-link-aware key only when both platform IDs are available."""

    if snapshot.device_id is None or snapshot.file_id is None:
        return None
    return snapshot.device_id, snapshot.file_id


def identity_mismatch_codes(
    expected: FileIdentitySnapshot, actual: FileIdentitySnapshot
) -> tuple[str, ...]:
    """Describe changes, falling back to size/mtime when IDs are unavailable."""

    codes: list[str] = []
    if (
        expected.device_id is not None
        and actual.device_id is not None
        and expected.device_id != actual.device_id
    ):
        codes.append("source_replaced")
    if (
        expected.file_id is not None
        and actual.file_id is not None
        and expected.file_id != actual.file_id
    ):
        codes.append("source_replaced")
    if expected.size != actual.size:
        codes.append("source_size_changed")
    if expected.mtime_ns != actual.mtime_ns:
        codes.append("source_mtime_changed")
    return tuple(dict.fromkeys(codes))


def identities_match(
    expected: FileIdentitySnapshot, actual: FileIdentitySnapshot
) -> bool:
    return not identity_mismatch_codes(expected, actual)

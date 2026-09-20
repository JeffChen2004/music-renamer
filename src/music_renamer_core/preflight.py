"""Read-only validation of a previously created rename plan."""

from __future__ import annotations

import stat
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from .identity import (
    FileIdentityError,
    capture_file_identity,
    identity_mismatch_codes,
    physical_identity_key,
)
from .models import (
    FileIdentitySnapshot,
    PreflightResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    ValidationIssue,
)
from .pathing import (
    exact_path_key,
    find_windows_equivalent_entry,
    windows_path_key,
)


_ACTIONABLE = (RenameStatus.READY, RenameStatus.WARNING)
_SUPPORTED_SUFFIXES = {".opus", ".m4a"}


def preflight(plan: RenamePlan) -> PreflightResult:
    """Validate current filesystem state without making any changes."""

    issues: list[ValidationIssue] = []
    current_identities: dict[UUID, FileIdentitySnapshot] = {}

    for item in plan.items:
        if item.status is RenameStatus.ERROR:
            issues.append(_issue("plan_item_error", "Plan contains an error item", item))
            continue
        if not item.source_path.is_absolute():
            issues.append(
                _issue("source_not_absolute", "Source path is not absolute", item)
            )
        if item.destination_path is not None and not item.destination_path.is_absolute():
            issues.append(
                _issue(
                    "destination_not_absolute",
                    "Destination path is not absolute",
                    item,
                    item.destination_path,
                )
            )
        if item.source_path.suffix.lower() not in _SUPPORTED_SUFFIXES:
            issues.append(
                _issue("unsupported_extension", "Unsupported source extension", item)
            )
        if (
            item.destination_path is not None
            and item.destination_path.suffix.lower() != item.source_path.suffix.lower()
        ):
            issues.append(
                _issue(
                    "extension_changed",
                    "Destination does not preserve the source extension",
                    item,
                    item.destination_path,
                )
            )

        actual: FileIdentitySnapshot | None = None
        try:
            actual = capture_file_identity(item.source_path)
        except FileIdentityError as exc:
            issues.append(_issue(exc.code, str(exc), item, exc.path))
        if actual is not None:
            current_identities[item.item_id] = actual

        if item.source_identity is None:
            issues.append(
                _issue(
                    "source_identity_missing",
                    "Plan item has no source identity snapshot",
                    item,
                )
            )
        elif actual is not None:
            for code in identity_mismatch_codes(item.source_identity, actual):
                messages = {
                    "source_replaced": "Source identity no longer matches the plan",
                    "source_size_changed": "Source size changed after planning",
                    "source_mtime_changed": "Source modification time changed after planning",
                }
                issues.append(_issue(code, messages[code], item))

        destination = item.destination_path
        if destination is None:
            if item.status in _ACTIONABLE:
                issues.append(
                    _issue(
                        "destination_missing_from_plan",
                        "Actionable item has no destination",
                        item,
                    )
                )
            continue
        if windows_path_key(destination.parent) != windows_path_key(
            item.source_path.parent
        ):
            issues.append(
                _issue(
                    "cross_directory_rename",
                    "Only same-directory rename is supported",
                    item,
                    destination,
                )
            )
        issues.extend(
            _validate_destination_parent(item, actual or item.source_identity)
        )

    issues.extend(_duplicate_issues(plan, current_identities))
    issues.extend(_destination_issues(plan))
    return PreflightResult(
        plan_id=plan.plan_id,
        checked_at=datetime.now(timezone.utc),
        issues=tuple(issues),
    )


def _validate_destination_parent(
    item: RenamePlanItem, source_identity: FileIdentitySnapshot | None
) -> list[ValidationIssue]:
    destination = item.destination_path
    assert destination is not None
    parent = destination.parent
    try:
        result = parent.lstat()
    except FileNotFoundError:
        return [
            _issue(
                "destination_parent_missing",
                "Destination parent does not exist",
                item,
                parent,
            )
        ]
    except OSError as exc:
        return [
            _issue(
                "destination_parent_stat_failed",
                f"Unable to inspect destination parent: {exc}",
                item,
                parent,
            )
        ]

    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    attributes = getattr(result, "st_file_attributes", 0)
    if stat.S_ISLNK(result.st_mode) or (reparse_flag and attributes & reparse_flag):
        return [
            _issue(
                "destination_parent_link",
                "Linked or reparse-point destination directories are not supported",
                item,
                parent,
            )
        ]
    if not stat.S_ISDIR(result.st_mode):
        return [
            _issue(
                "destination_parent_not_directory",
                "Destination parent is not a directory",
                item,
                parent,
            )
        ]
    parent_device = getattr(result, "st_dev", None)
    if (
        source_identity is not None
        and source_identity.device_id is not None
        and parent_device is not None
        and source_identity.device_id != int(parent_device)
    ):
        return [
            _issue(
                "cross_filesystem_rename",
                "Source and destination are on different filesystems",
                item,
                parent,
            )
        ]
    return []


def _duplicate_issues(
    plan: RenamePlan,
    current_identities: dict[UUID, FileIdentitySnapshot],
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    sources: dict[str, list[RenamePlanItem]] = defaultdict(list)
    destinations: dict[str, list[RenamePlanItem]] = defaultdict(list)
    physical: dict[tuple[int, int], list[RenamePlanItem]] = defaultdict(list)

    for item in plan.items:
        if item.status not in _ACTIONABLE:
            continue
        sources[windows_path_key(item.source_path)].append(item)
        if item.destination_path is not None:
            destinations[windows_path_key(item.destination_path)].append(item)
        identity = current_identities.get(item.item_id)
        if identity is not None:
            key = physical_identity_key(identity)
            if key is not None:
                physical[key].append(item)

    for group in sources.values():
        if len(group) > 1:
            issues.extend(
                _issue("duplicate_source", "Duplicate source in plan", item)
                for item in group
            )
    for group in destinations.values():
        if len(group) > 1:
            issues.extend(
                _issue(
                    "duplicate_destination",
                    "Duplicate destination in plan",
                    item,
                    item.destination_path,
                )
                for item in group
            )
    for group in physical.values():
        if len({windows_path_key(item.source_path) for item in group}) > 1:
            issues.extend(
                _issue(
                    "duplicate_physical_source",
                    "Different paths refer to the same physical source",
                    item,
                )
                for item in group
            )
    return issues


def _destination_issues(plan: RenamePlan) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    actionable = [item for item in plan.items if item.status in _ACTIONABLE]
    source_keys = {windows_path_key(item.source_path) for item in actionable}
    for item in actionable:
        destination = item.destination_path
        if destination is None:
            continue
        if exact_path_key(destination) == exact_path_key(item.source_path):
            continue
        if windows_path_key(destination) in source_keys:
            continue
        try:
            existing = find_windows_equivalent_entry(destination)
        except OSError as exc:
            issues.append(
                _issue(
                    "destination_check_failed",
                    f"Unable to inspect destination: {exc}",
                    item,
                    destination,
                )
            )
            continue
        if existing is not None:
            issues.append(
                _issue(
                    "unrelated_destination_exists",
                    "Destination is occupied by an unrelated entry",
                    item,
                    existing,
                )
            )
    return issues


def _issue(
    code: str,
    message: str,
    item: RenamePlanItem,
    path: Path | None = None,
) -> ValidationIssue:
    return ValidationIssue(
        code=code,
        message=message,
        path=path or item.source_path,
        item_id=item.item_id,
    )

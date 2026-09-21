"""Same-session Undo for successful rename execution records."""

from __future__ import annotations

import stat
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from .filesystem import FileSystem, LocalFileSystem, RenamePhase
from .identity import identities_match, physical_identity_key
from .models import (
    CompensationState,
    ExecutionResult,
    FileIdentitySnapshot,
    FinalLocation,
    ForwardState,
    OperationError,
    RenameOperationResult,
    RollbackState,
    TransactionOutcome,
    UndoOperationResult,
    UndoOutcome,
    UndoResult,
    UndoState,
    ValidationIssue,
)
from .pathing import exact_path_key, find_windows_equivalent_entry, windows_path_key


_MAX_TEMP_ATTEMPTS = 1000


class _UndoFailure(Exception):
    def __init__(self, code: str, message: str, path: Path | None = None) -> None:
        self.code = code
        self.path = path
        super().__init__(message)


@dataclass(slots=True)
class _UndoOperation:
    item: RenameOperationResult
    temporary_path: Path | None = None
    undo_state: UndoState = UndoState.NOT_STARTED
    undo_error: OperationError | None = None
    compensation_state: CompensationState = CompensationState.NOT_NEEDED
    compensation_errors: list[OperationError] = field(default_factory=list)
    current_location: FinalLocation = FinalLocation.DESTINATION


class UndoExecutor:
    """Reverse a successful execution record within the current process."""

    def __init__(self, *, filesystem: FileSystem | None = None) -> None:
        self.filesystem = filesystem or LocalFileSystem()
        self._successfully_undone: set[UUID] = set()

    def undo(self, transaction: ExecutionResult) -> UndoResult:
        undo_id = uuid4()
        started_at = datetime.now(timezone.utc)
        operations = [self._new_operation(item) for item in transaction.operations]

        if transaction.transaction_id in self._successfully_undone:
            issues = (
                ValidationIssue(
                    code="transaction_already_undone",
                    message="Transaction was already undone in this session",
                ),
            )
        else:
            issues = self._preflight(transaction)

        if issues:
            self._apply_admission_errors(operations, issues)
            return self._result(
                undo_id,
                transaction,
                started_at,
                UndoOutcome.PREFLIGHT_REJECTED,
                operations,
                issues,
            )

        actionable = [
            operation
            for operation in operations
            if operation.item.forward_state is ForwardState.COMMITTED
        ]
        failed = self._stage_all(actionable, undo_id)
        if failed is None:
            failed = self._restore_all(actionable)
        if failed is not None:
            compensation_complete = self._compensate(actionable)
            outcome = (
                UndoOutcome.FAILED_RESTORED
                if compensation_complete
                else UndoOutcome.FAILED_RESTORE_INCOMPLETE
            )
            return self._result(
                undo_id,
                transaction,
                started_at,
                outcome,
                operations,
            )

        result = self._result(
            undo_id,
            transaction,
            started_at,
            UndoOutcome.SUCCEEDED,
            operations,
        )
        self._successfully_undone.add(transaction.transaction_id)
        return result

    @staticmethod
    def _new_operation(item: RenameOperationResult) -> _UndoOperation:
        if item.forward_state is ForwardState.NOT_APPLICABLE:
            return _UndoOperation(
                item=item,
                undo_state=UndoState.NOT_APPLICABLE,
                current_location=item.final_location,
            )
        return _UndoOperation(item=item)

    def _preflight(self, transaction: ExecutionResult) -> tuple[ValidationIssue, ...]:
        issues: list[ValidationIssue] = []
        if transaction.outcome is not TransactionOutcome.SUCCEEDED:
            issues.append(
                ValidationIssue(
                    code="transaction_not_successful",
                    message="Only a successful rename transaction can be undone",
                )
            )
            return tuple(issues)

        actionable = [
            item
            for item in transaction.operations
            if item.forward_state is ForwardState.COMMITTED
        ]
        if not actionable:
            issues.append(
                ValidationIssue(
                    code="transaction_has_no_committed_operations",
                    message="Successful transaction has no committed rename operations",
                )
            )

        item_ids: dict[UUID, int] = defaultdict(int)
        source_keys: dict[str, list[RenameOperationResult]] = defaultdict(list)
        destination_keys: dict[str, list[RenameOperationResult]] = defaultdict(list)
        current_identities: dict[UUID, FileIdentitySnapshot] = {}

        for item in transaction.operations:
            item_ids[item.item_id] += 1
            if item.forward_state is ForwardState.NOT_APPLICABLE:
                issues.extend(self._validate_non_actionable_item(item))
                continue
            if item.forward_state is not ForwardState.COMMITTED:
                issues.append(
                    self._issue(
                        "malformed_forward_state",
                        "Successful transaction contains a non-committed operation",
                        item,
                    )
                )
                continue

            source_keys[windows_path_key(item.source_path)].append(item)
            if item.destination_path is not None:
                destination_keys[windows_path_key(item.destination_path)].append(item)
            issues.extend(self._validate_record_item(item))

            if item.destination_path is None or item.post_execution_identity is None:
                continue
            try:
                if not self.filesystem.exact_entry_exists(item.destination_path):
                    issues.append(
                        self._issue(
                            "undo_destination_missing",
                            "Successful destination no longer exists with the recorded name",
                            item,
                            item.destination_path,
                        )
                    )
                    continue
                actual = self.filesystem.capture_identity(item.destination_path)
            except OSError as exc:
                issues.append(
                    self._issue(
                        "undo_destination_invalid",
                        f"Unable to inspect successful destination: {exc}",
                        item,
                        item.destination_path,
                    )
                )
                continue
            current_identities[item.item_id] = actual
            if not identities_match(item.post_execution_identity, actual):
                issues.append(
                    self._issue(
                        "undo_destination_identity_changed",
                        "Successful destination was modified or replaced",
                        item,
                        item.destination_path,
                    )
                )

        for item_id, count in item_ids.items():
            if count > 1:
                issues.append(
                    ValidationIssue(
                        code="duplicate_transaction_item_id",
                        message="Transaction contains a duplicate item ID",
                        item_id=item_id,
                    )
                )
        issues.extend(self._duplicate_path_issues(source_keys, "source"))
        issues.extend(self._duplicate_path_issues(destination_keys, "destination"))
        issues.extend(self._physical_identity_issues(actionable, current_identities))

        destination_key_set = set(destination_keys)
        for item in actionable:
            source_key = windows_path_key(item.source_path)
            if source_key in destination_key_set:
                continue
            try:
                existing = find_windows_equivalent_entry(item.source_path)
            except OSError as exc:
                issues.append(
                    self._issue(
                        "undo_source_check_failed",
                        f"Unable to inspect original source path: {exc}",
                        item,
                        item.source_path,
                    )
                )
                continue
            if existing is not None:
                issues.append(
                    self._issue(
                        "undo_source_occupied",
                        "Original source path is occupied by an unrelated entry",
                        item,
                        existing,
                    )
                )

        return tuple(issues)

    @staticmethod
    def _validate_non_actionable_item(
        item: RenameOperationResult,
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        destination = item.destination_path
        if (
            destination is None
            or exact_path_key(destination) != exact_path_key(item.source_path)
            or item.temporary_path is not None
            or item.forward_error is not None
            or item.rollback_state is not RollbackState.NOT_NEEDED
            or item.rollback_error is not None
            or item.final_location is not FinalLocation.SOURCE
            or item.final_path is None
            or exact_path_key(item.final_path) != exact_path_key(item.source_path)
            or item.post_execution_identity is not None
        ):
            issues.append(
                UndoExecutor._issue(
                    "malformed_non_actionable_operation",
                    "Successful transaction contains an inconsistent no-op operation",
                    item,
                )
            )
        return issues

    def _validate_record_item(
        self, item: RenameOperationResult
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        destination = item.destination_path
        if not item.source_path.is_absolute():
            issues.append(
                self._issue(
                    "undo_source_not_absolute",
                    "Recorded original source path is not absolute",
                    item,
                )
            )
        if destination is None:
            issues.append(
                self._issue(
                    "undo_destination_missing_from_record",
                    "Committed operation has no destination path",
                    item,
                )
            )
            return issues
        if not destination.is_absolute():
            issues.append(
                self._issue(
                    "undo_destination_not_absolute",
                    "Recorded destination path is not absolute",
                    item,
                    destination,
                )
            )
        if windows_path_key(destination.parent) != windows_path_key(
            item.source_path.parent
        ):
            issues.append(
                self._issue(
                    "undo_cross_directory",
                    "Undo only supports same-directory rename records",
                    item,
                    destination,
                )
            )
        if destination.suffix.lower() != item.source_path.suffix.lower():
            issues.append(
                self._issue(
                    "undo_extension_changed",
                    "Recorded destination does not preserve the source extension",
                    item,
                    destination,
                )
            )
        if item.temporary_path is None:
            issues.append(
                self._issue(
                    "undo_forward_temp_missing",
                    "Committed operation has no recorded forward temporary path",
                    item,
                )
            )
        if item.post_execution_identity is None:
            issues.append(
                self._issue(
                    "undo_identity_missing",
                    "Committed operation has no post-execution identity",
                    item,
                    destination,
                )
            )
        if item.forward_error is not None:
            issues.append(
                self._issue(
                    "malformed_forward_error",
                    "Committed operation unexpectedly contains a forward error",
                    item,
                )
            )
        if item.rollback_state is not RollbackState.NOT_NEEDED or item.rollback_error:
            issues.append(
                self._issue(
                    "malformed_rollback_state",
                    "Successful operation contains rollback activity",
                    item,
                )
            )
        if item.final_location is not FinalLocation.DESTINATION:
            issues.append(
                self._issue(
                    "malformed_final_location",
                    "Committed operation was not recorded at its destination",
                    item,
                    item.final_path,
                )
            )
        if item.final_path is None or exact_path_key(item.final_path) != exact_path_key(
            destination
        ):
            issues.append(
                self._issue(
                    "malformed_final_path",
                    "Committed operation final path does not match its destination",
                    item,
                    item.final_path,
                )
            )
        identity = item.post_execution_identity
        if identity is not None:
            issues.extend(self._validate_parent_filesystem(item, identity))
        return issues

    @staticmethod
    def _validate_parent_filesystem(
        item: RenameOperationResult, identity: FileIdentitySnapshot
    ) -> list[ValidationIssue]:
        destination = item.destination_path
        assert destination is not None
        parent = destination.parent
        try:
            result = parent.lstat()
        except OSError as exc:
            return [
                UndoExecutor._issue(
                    "undo_parent_invalid",
                    f"Unable to inspect rename directory: {exc}",
                    item,
                    parent,
                )
            ]
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        attributes = getattr(result, "st_file_attributes", 0)
        if stat.S_ISLNK(result.st_mode) or (reparse_flag and attributes & reparse_flag):
            return [
                UndoExecutor._issue(
                    "undo_parent_link",
                    "Linked or reparse-point directories are not supported",
                    item,
                    parent,
                )
            ]
        if not stat.S_ISDIR(result.st_mode):
            return [
                UndoExecutor._issue(
                    "undo_parent_not_directory",
                    "Recorded rename parent is not a directory",
                    item,
                    parent,
                )
            ]
        parent_device = getattr(result, "st_dev", None)
        if (
            identity.device_id is not None
            and parent_device is not None
            and identity.device_id != int(parent_device)
        ):
            return [
                UndoExecutor._issue(
                    "undo_cross_filesystem",
                    "Destination identity and rename directory are on different filesystems",
                    item,
                    parent,
                )
            ]
        return []

    @staticmethod
    def _duplicate_path_issues(
        groups: dict[str, list[RenameOperationResult]], kind: str
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for group in groups.values():
            if len(group) <= 1:
                continue
            issues.extend(
                UndoExecutor._issue(
                    f"duplicate_undo_{kind}",
                    f"Transaction contains a duplicate Undo {kind} path",
                    item,
                    item.source_path if kind == "source" else item.destination_path,
                )
                for item in group
            )
        return issues

    @staticmethod
    def _physical_identity_issues(
        items: list[RenameOperationResult],
        identities: dict[UUID, FileIdentitySnapshot],
    ) -> list[ValidationIssue]:
        groups: dict[tuple[int, int], list[RenameOperationResult]] = defaultdict(list)
        for item in items:
            identity = identities.get(item.item_id)
            if identity is None:
                continue
            key = physical_identity_key(identity)
            if key is not None:
                groups[key].append(item)
        issues: list[ValidationIssue] = []
        for group in groups.values():
            if len(group) > 1:
                issues.extend(
                    UndoExecutor._issue(
                        "duplicate_undo_physical_file",
                        "Multiple Undo items refer to the same physical file",
                        item,
                        item.destination_path,
                    )
                    for item in group
                )
        return issues

    def _stage_all(
        self, operations: list[_UndoOperation], undo_id: UUID
    ) -> _UndoOperation | None:
        for operation in operations:
            try:
                self._stage(operation, undo_id)
            except Exception as exc:
                operation.undo_state = UndoState.FAILED
                operation.undo_error = self._operation_error(
                    "undo_stage_failed", exc, operation.item.destination_path
                )
                return operation
        return None

    def _stage(self, operation: _UndoOperation, undo_id: UUID) -> None:
        expected = self._required_identity(operation)
        destination = operation.item.destination_path
        if destination is None:
            raise _UndoFailure(
                "undo_destination_missing_from_record",
                "Undo operation has no destination path",
            )
        for attempt in range(_MAX_TEMP_ATTEMPTS):
            temporary = self._temporary_path(operation, undo_id, attempt)
            if self.filesystem.entry_exists(temporary):
                continue
            self._verify_identity(
                destination, expected, "undo_destination_identity_changed"
            )
            operation.temporary_path = temporary
            try:
                self.filesystem.rename_no_replace(
                    destination, temporary, phase=RenamePhase.UNDO_STAGE
                )
            except FileExistsError:
                continue
            operation.current_location = FinalLocation.TEMPORARY
            operation.undo_state = UndoState.STAGED
            self._verify_identity(temporary, expected, "undo_staged_identity_mismatch")
            return
        raise _UndoFailure(
            "undo_temporary_path_exhausted",
            "Unable to allocate a unique Undo temporary path",
            destination.parent,
        )

    def _restore_all(
        self, operations: list[_UndoOperation]
    ) -> _UndoOperation | None:
        for operation in operations:
            try:
                self._restore(operation)
            except Exception as exc:
                operation.undo_state = UndoState.FAILED
                operation.undo_error = self._operation_error(
                    "undo_restore_failed", exc, operation.item.source_path
                )
                return operation
        return None

    def _restore(self, operation: _UndoOperation) -> None:
        temporary = operation.temporary_path
        if temporary is None:
            raise _UndoFailure(
                "undo_temporary_path_missing",
                "Undo operation has no temporary path",
            )
        expected = self._required_identity(operation)
        self._verify_identity(temporary, expected, "undo_temporary_identity_changed")
        self.filesystem.rename_no_replace(
            temporary,
            operation.item.source_path,
            phase=RenamePhase.UNDO_RESTORE,
        )
        operation.current_location = FinalLocation.SOURCE
        operation.undo_state = UndoState.RESTORED
        self._verify_identity(
            operation.item.source_path, expected, "undo_restored_identity_mismatch"
        )

    def _compensate(self, operations: list[_UndoOperation]) -> bool:
        # Return already-restored original paths to their reserved Undo temps.
        for operation in operations:
            if operation.current_location is not FinalLocation.SOURCE:
                continue
            operation.compensation_state = CompensationState.NOT_ATTEMPTED
            try:
                self._compensation_move(
                    operation,
                    operation.item.source_path,
                    operation.temporary_path,
                    RenamePhase.UNDO_COMPENSATE_EVACUATE,
                    FinalLocation.TEMPORARY,
                )
            except Exception as exc:
                operation.compensation_state = CompensationState.FAILED
                operation.compensation_errors.append(
                    self._operation_error(
                        "undo_compensation_evacuate_failed",
                        exc,
                        operation.item.source_path,
                    )
                )

        # Rebuild the successful-renamed state from every available Undo temp.
        for operation in operations:
            if operation.current_location is not FinalLocation.TEMPORARY:
                continue
            if operation.compensation_state is not CompensationState.FAILED:
                operation.compensation_state = CompensationState.NOT_ATTEMPTED
            try:
                self._compensation_move(
                    operation,
                    operation.temporary_path,
                    operation.item.destination_path,
                    RenamePhase.UNDO_COMPENSATE_RESTORE,
                    FinalLocation.DESTINATION,
                )
                if not operation.compensation_errors:
                    operation.compensation_state = CompensationState.SUCCEEDED
            except Exception as exc:
                operation.compensation_state = CompensationState.FAILED
                operation.compensation_errors.append(
                    self._operation_error(
                        "undo_compensation_restore_failed",
                        exc,
                        operation.item.destination_path,
                    )
                )

        return all(
            operation.current_location is FinalLocation.DESTINATION
            and operation.compensation_state is not CompensationState.FAILED
            for operation in operations
        )

    def _compensation_move(
        self,
        operation: _UndoOperation,
        source: Path | None,
        destination: Path | None,
        phase: RenamePhase,
        resulting_location: FinalLocation,
    ) -> None:
        if source is None or destination is None:
            raise _UndoFailure(
                "undo_compensation_path_missing",
                "Undo compensation is missing a source or destination path",
            )
        expected = self._required_identity(operation)
        self._verify_identity(source, expected, "undo_compensation_identity_mismatch")
        self.filesystem.rename_no_replace(source, destination, phase=phase)
        operation.current_location = resulting_location
        self._verify_identity(destination, expected, "undo_compensation_identity_mismatch")

    def _verify_identity(
        self, path: Path, expected: FileIdentitySnapshot, code: str
    ) -> None:
        actual = self.filesystem.capture_identity(path)
        if not identities_match(expected, actual):
            raise _UndoFailure(code, f"File identity does not match: {path}", path)

    @staticmethod
    def _required_identity(operation: _UndoOperation) -> FileIdentitySnapshot:
        identity = operation.item.post_execution_identity
        if identity is None:
            raise _UndoFailure(
                "undo_identity_missing",
                "Undo operation has no post-execution identity",
                operation.item.destination_path,
            )
        return identity

    @staticmethod
    def _temporary_path(
        operation: _UndoOperation, undo_id: UUID, attempt: int
    ) -> Path:
        suffix = "" if attempt == 0 else f"-{attempt}"
        name = (
            f".music-renamer-undo-{undo_id.hex}-"
            f"{operation.item.item_id.hex}{suffix}.tmp"
        )
        return operation.item.source_path.parent / name

    @staticmethod
    def _apply_admission_errors(
        operations: list[_UndoOperation], issues: tuple[ValidationIssue, ...]
    ) -> None:
        issue_by_item = {
            issue.item_id: issue for issue in issues if issue.item_id is not None
        }
        for operation in operations:
            issue = issue_by_item.get(operation.item.item_id)
            if issue is None or operation.undo_state is UndoState.NOT_APPLICABLE:
                continue
            operation.undo_error = OperationError(
                code=issue.code,
                message=issue.message,
                path=issue.path,
            )

    def _result(
        self,
        undo_id: UUID,
        transaction: ExecutionResult,
        started_at: datetime,
        outcome: UndoOutcome,
        operations: list[_UndoOperation],
        preflight_issues: tuple[ValidationIssue, ...] = (),
    ) -> UndoResult:
        return UndoResult(
            undo_id=undo_id,
            transaction_id=transaction.transaction_id,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc),
            outcome=outcome,
            operations=tuple(self._finalize(operation) for operation in operations),
            preflight_issues=preflight_issues,
        )

    def _finalize(self, operation: _UndoOperation) -> UndoOperationResult:
        location, path = self._observe(operation)
        return UndoOperationResult(
            item_id=operation.item.item_id,
            destination_path=operation.item.destination_path,
            temporary_path=operation.temporary_path,
            source_path=operation.item.source_path,
            undo_state=operation.undo_state,
            undo_error=operation.undo_error,
            compensation_state=operation.compensation_state,
            compensation_errors=tuple(operation.compensation_errors),
            final_location=location,
            final_path=path,
        )

    def _observe(self, operation: _UndoOperation) -> tuple[FinalLocation, Path | None]:
        expected = operation.item.post_execution_identity
        candidates = (
            (FinalLocation.SOURCE, operation.item.source_path),
            (FinalLocation.TEMPORARY, operation.temporary_path),
            (FinalLocation.DESTINATION, operation.item.destination_path),
        )
        matches: list[tuple[FinalLocation, Path]] = []
        any_entry = False
        seen: set[str] = set()
        for location, path in candidates:
            if path is None:
                continue
            key = exact_path_key(path)
            if key in seen:
                continue
            seen.add(key)
            try:
                if not self.filesystem.exact_entry_exists(path):
                    continue
                any_entry = True
                actual = self.filesystem.capture_identity(path)
                if expected is None or identities_match(expected, actual):
                    matches.append((location, path))
            except OSError:
                any_entry = True
        if len(matches) == 1:
            return matches[0]
        if not any_entry:
            return FinalLocation.MISSING, None
        return FinalLocation.UNKNOWN, None

    @staticmethod
    def _issue(
        code: str,
        message: str,
        item: RenameOperationResult,
        path: Path | None = None,
    ) -> ValidationIssue:
        return ValidationIssue(
            code=code,
            message=message,
            path=path or item.source_path,
            item_id=item.item_id,
        )

    @staticmethod
    def _operation_error(
        default_code: str, exc: Exception, path: Path | None
    ) -> OperationError:
        code = exc.code if isinstance(exc, _UndoFailure) else default_code
        error_path = exc.path if isinstance(exc, _UndoFailure) else path
        return OperationError(
            code=code,
            message=str(exc),
            exception_type=type(exc).__name__,
            errno=getattr(exc, "errno", None),
            winerror=getattr(exc, "winerror", None),
            path=error_path,
        )

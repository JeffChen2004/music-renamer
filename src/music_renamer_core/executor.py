"""Two-phase rename execution with best-effort compensating rollback."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from .filesystem import FileSystem, LocalFileSystem, RenamePhase
from .identity import identities_match
from .models import (
    ExecutionResult,
    FileIdentitySnapshot,
    FinalLocation,
    ForwardState,
    OperationError,
    RenameOperationResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    RollbackState,
    TransactionOutcome,
    ValidationIssue,
)
from .pathing import exact_path_key
from .preflight import preflight


_ACTIONABLE = (RenameStatus.READY, RenameStatus.WARNING)
_MAX_TEMP_ATTEMPTS = 1000


class _ExecutionFailure(Exception):
    def __init__(self, code: str, message: str, path: Path | None = None) -> None:
        self.code = code
        self.path = path
        super().__init__(message)


@dataclass(slots=True)
class _Operation:
    item: RenamePlanItem
    temporary_path: Path | None = None
    forward_state: ForwardState = ForwardState.NOT_STARTED
    forward_error: OperationError | None = None
    rollback_state: RollbackState = RollbackState.NOT_NEEDED
    rollback_error: OperationError | None = None
    current_location: FinalLocation = FinalLocation.SOURCE


class RenameExecutor:
    """Execute an immutable plan without revisiting naming decisions."""

    def __init__(self, *, filesystem: FileSystem | None = None) -> None:
        self.filesystem = filesystem or LocalFileSystem()

    def execute(
        self, plan: RenamePlan, *, allow_warnings: bool = False
    ) -> ExecutionResult:
        transaction_id = uuid4()
        started_at = datetime.now(timezone.utc)
        operations = [self._new_operation(item) for item in plan.items]

        preflight_result = preflight(plan)
        admission_issues = list(preflight_result.issues)
        if not allow_warnings:
            admission_issues.extend(
                ValidationIssue(
                    code="warning_not_acknowledged",
                    message="Warning items require explicit acknowledgement",
                    path=item.source_path,
                    item_id=item.item_id,
                )
                for item in plan.items
                if item.status is RenameStatus.WARNING
            )

        if admission_issues:
            self._apply_admission_errors(operations, admission_issues)
            return self._result(
                transaction_id,
                plan,
                started_at,
                TransactionOutcome.PREFLIGHT_REJECTED,
                operations,
                tuple(admission_issues),
            )

        actionable = [
            operation
            for operation in operations
            if operation.item.status in _ACTIONABLE
        ]
        if not actionable:
            return self._result(
                transaction_id,
                plan,
                started_at,
                TransactionOutcome.NO_OP,
                operations,
            )

        failed = self._stage_all(actionable, transaction_id)
        if failed is None:
            failed = self._commit_all(actionable)
        if failed is not None:
            rollback_complete = self._rollback(actionable)
            outcome = (
                TransactionOutcome.FAILED_ROLLED_BACK
                if rollback_complete
                else TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE
            )
            return self._result(
                transaction_id,
                plan,
                started_at,
                outcome,
                operations,
            )

        return self._result(
            transaction_id,
            plan,
            started_at,
            TransactionOutcome.SUCCEEDED,
            operations,
        )

    @staticmethod
    def _new_operation(item: RenamePlanItem) -> _Operation:
        if item.status is RenameStatus.UNCHANGED:
            return _Operation(item=item, forward_state=ForwardState.NOT_APPLICABLE)
        return _Operation(item=item)

    def _stage_all(
        self, operations: list[_Operation], transaction_id: UUID
    ) -> _Operation | None:
        for operation in operations:
            try:
                self._stage(operation, transaction_id)
            except Exception as exc:
                operation.forward_state = ForwardState.FAILED
                operation.forward_error = self._operation_error(
                    "stage_failed", exc, operation.item.source_path
                )
                return operation
        return None

    def _stage(self, operation: _Operation, transaction_id: UUID) -> None:
        expected = self._required_identity(operation)
        for attempt in range(_MAX_TEMP_ATTEMPTS):
            temporary = self._temporary_path(operation, transaction_id, attempt)
            if self.filesystem.entry_exists(temporary):
                continue

            self._verify_identity(
                operation.item.source_path,
                expected,
                "source_identity_changed",
            )
            operation.temporary_path = temporary
            try:
                self.filesystem.rename_no_replace(
                    operation.item.source_path,
                    temporary,
                    phase=RenamePhase.STAGE,
                )
            except FileExistsError:
                # A race may have occupied the candidate after allocation.
                continue

            operation.current_location = FinalLocation.TEMPORARY
            operation.forward_state = ForwardState.STAGED
            self._verify_identity(
                temporary,
                expected,
                "staged_identity_mismatch",
            )
            return

        raise _ExecutionFailure(
            "temporary_path_exhausted",
            "Unable to allocate a unique transaction temporary path",
            operation.item.source_path.parent,
        )

    def _commit_all(self, operations: list[_Operation]) -> _Operation | None:
        for operation in operations:
            try:
                self._commit(operation)
            except Exception as exc:
                operation.forward_state = ForwardState.FAILED
                operation.forward_error = self._operation_error(
                    "commit_failed", exc, operation.item.destination_path
                )
                return operation
        return None

    def _commit(self, operation: _Operation) -> None:
        expected = self._required_identity(operation)
        temporary = operation.temporary_path
        destination = operation.item.destination_path
        if temporary is None or destination is None:
            raise _ExecutionFailure(
                "invalid_operation",
                "Actionable operation is missing a temporary or destination path",
            )

        self._verify_identity(
            temporary,
            expected,
            "temporary_identity_changed",
        )
        self.filesystem.rename_no_replace(
            temporary,
            destination,
            phase=RenamePhase.COMMIT,
        )
        operation.current_location = FinalLocation.DESTINATION
        operation.forward_state = ForwardState.COMMITTED
        self._verify_identity(
            destination,
            expected,
            "destination_identity_mismatch",
        )

    def _rollback(self, operations: list[_Operation]) -> bool:
        # First evacuate every committed destination back to its reserved temp.
        for operation in operations:
            if operation.current_location is not FinalLocation.DESTINATION:
                continue
            operation.rollback_state = RollbackState.NOT_ATTEMPTED
            try:
                self._rollback_move(
                    operation,
                    operation.item.destination_path,
                    operation.temporary_path,
                    RenamePhase.ROLLBACK_EVACUATE,
                    FinalLocation.TEMPORARY,
                )
            except Exception as exc:
                operation.rollback_state = RollbackState.FAILED
                operation.rollback_error = self._operation_error(
                    "rollback_evacuate_failed",
                    exc,
                    operation.item.destination_path,
                )

        # Then restore every available transaction temp to its original source.
        for operation in operations:
            if operation.current_location is not FinalLocation.TEMPORARY:
                continue
            operation.rollback_state = RollbackState.NOT_ATTEMPTED
            try:
                self._rollback_move(
                    operation,
                    operation.temporary_path,
                    operation.item.source_path,
                    RenamePhase.ROLLBACK_RESTORE,
                    FinalLocation.SOURCE,
                )
                operation.rollback_state = RollbackState.SUCCEEDED
            except Exception as exc:
                operation.rollback_state = RollbackState.FAILED
                operation.rollback_error = self._operation_error(
                    "rollback_restore_failed",
                    exc,
                    operation.item.source_path,
                )

        return all(
            operation.current_location is FinalLocation.SOURCE
            and operation.rollback_state is not RollbackState.FAILED
            for operation in operations
        )

    def _rollback_move(
        self,
        operation: _Operation,
        source: Path | None,
        destination: Path | None,
        phase: RenamePhase,
        resulting_location: FinalLocation,
    ) -> None:
        if source is None or destination is None:
            raise _ExecutionFailure(
                "rollback_path_missing",
                "Rollback operation is missing a source or destination path",
            )
        expected = self._required_identity(operation)
        self._verify_identity(source, expected, "rollback_identity_mismatch")
        self.filesystem.rename_no_replace(source, destination, phase=phase)
        operation.current_location = resulting_location
        self._verify_identity(destination, expected, "rollback_identity_mismatch")

    def _verify_identity(
        self,
        path: Path,
        expected: FileIdentitySnapshot,
        code: str,
    ) -> None:
        actual = self.filesystem.capture_identity(path)
        if not identities_match(expected, actual):
            raise _ExecutionFailure(
                code,
                f"File identity does not match the rename plan: {path}",
                path,
            )

    @staticmethod
    def _required_identity(operation: _Operation) -> FileIdentitySnapshot:
        identity = operation.item.source_identity
        if identity is None:
            raise _ExecutionFailure(
                "source_identity_missing",
                "Actionable operation has no source identity snapshot",
                operation.item.source_path,
            )
        return identity

    @staticmethod
    def _temporary_path(
        operation: _Operation, transaction_id: UUID, attempt: int
    ) -> Path:
        suffix = "" if attempt == 0 else f"-{attempt}"
        name = (
            f".music-renamer-{transaction_id.hex}-"
            f"{operation.item.item_id.hex}{suffix}.tmp"
        )
        return operation.item.source_path.parent / name

    def _apply_admission_errors(
        self,
        operations: list[_Operation],
        issues: list[ValidationIssue],
    ) -> None:
        issue_by_item = {
            issue.item_id: issue for issue in issues if issue.item_id is not None
        }
        for operation in operations:
            issue = issue_by_item.get(operation.item.item_id)
            if issue is None or operation.forward_state is ForwardState.NOT_APPLICABLE:
                continue
            operation.forward_error = OperationError(
                code=issue.code,
                message=issue.message,
                path=issue.path,
            )

    def _result(
        self,
        transaction_id: UUID,
        plan: RenamePlan,
        started_at: datetime,
        outcome: TransactionOutcome,
        operations: list[_Operation],
        preflight_issues: tuple[ValidationIssue, ...] = (),
    ) -> ExecutionResult:
        return ExecutionResult(
            transaction_id=transaction_id,
            plan_id=plan.plan_id,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc),
            outcome=outcome,
            operations=tuple(self._finalize(operation) for operation in operations),
            preflight_issues=preflight_issues,
        )

    def _finalize(self, operation: _Operation) -> RenameOperationResult:
        location, path, identity = self._observe(operation)
        return RenameOperationResult(
            item_id=operation.item.item_id,
            source_path=operation.item.source_path,
            temporary_path=operation.temporary_path,
            destination_path=operation.item.destination_path,
            forward_state=operation.forward_state,
            forward_error=operation.forward_error,
            rollback_state=operation.rollback_state,
            rollback_error=operation.rollback_error,
            final_location=location,
            final_path=path,
            post_execution_identity=(
                identity
                if operation.forward_state is ForwardState.COMMITTED
                and location is FinalLocation.DESTINATION
                else None
            ),
        )

    def _observe(
        self, operation: _Operation
    ) -> tuple[FinalLocation, Path | None, FileIdentitySnapshot | None]:
        expected = operation.item.source_identity
        candidates = (
            (FinalLocation.SOURCE, operation.item.source_path),
            (FinalLocation.TEMPORARY, operation.temporary_path),
            (FinalLocation.DESTINATION, operation.item.destination_path),
        )
        matches: list[tuple[FinalLocation, Path, FileIdentitySnapshot]] = []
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
                    matches.append((location, path, actual))
            except OSError:
                any_entry = True

        if len(matches) == 1:
            return matches[0]
        if not any_entry:
            return FinalLocation.MISSING, None, None
        return FinalLocation.UNKNOWN, None, None

    @staticmethod
    def _operation_error(
        default_code: str,
        exc: Exception,
        path: Path | None,
    ) -> OperationError:
        code = exc.code if isinstance(exc, _ExecutionFailure) else default_code
        error_path = exc.path if isinstance(exc, _ExecutionFailure) else path
        return OperationError(
            code=code,
            message=str(exc),
            exception_type=type(exc).__name__,
            errno=getattr(exc, "errno", None),
            winerror=getattr(exc, "winerror", None),
            path=error_path,
        )

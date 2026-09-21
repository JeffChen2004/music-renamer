from pathlib import Path
from dataclasses import replace

from music_renamer_core import (
    FinalLocation,
    RenameExecutor,
    RenamePhase,
    RollbackState,
    TransactionOutcome,
)

from executor_helpers import (
    InstrumentedFileSystem,
    make_plan,
    transaction_temps,
)


def _assert_originals(directory: Path, *names: str) -> None:
    for name in names:
        assert (directory / name).read_bytes() == f"content:{name}".encode()


def test_source_identity_changed_immediately_before_stage(tmp_path: Path) -> None:
    class IdentityChangingFileSystem(InstrumentedFileSystem):
        changed = False

        def capture_identity(self, path: Path):
            if path.name == "source.opus" and not self.changed:
                self.changed = True
                path.write_bytes(b"externally changed")
            return super().capture_identity(path)

    plan = make_plan(tmp_path, {"source.opus": "target"})
    filesystem = IdentityChangingFileSystem()

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLED_BACK
    assert result.operations[0].forward_error is not None
    assert result.operations[0].forward_error.code == "source_identity_changed"
    assert filesystem.calls == []


def test_destination_appears_between_preflight_and_commit(tmp_path: Path) -> None:
    def occupy_destination(source: Path, destination: Path, count: int) -> None:
        if count == 1:
            destination.write_bytes(b"unrelated")

    filesystem = InstrumentedFileSystem(
        hooks={RenamePhase.COMMIT: occupy_destination}
    )
    plan = make_plan(tmp_path, {"source.opus": "target"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLED_BACK
    assert (tmp_path / "target.opus").read_bytes() == b"unrelated"
    assert (tmp_path / "source.opus").read_bytes() == b"content:source.opus"
    assert not transaction_temps(tmp_path)


def test_first_stage_failure_changes_nothing(tmp_path: Path) -> None:
    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.STAGE: {1}}
    )
    plan = make_plan(tmp_path, {"A.opus": "X", "B.opus": "Y"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLED_BACK
    _assert_originals(tmp_path, "A.opus", "B.opus")
    assert not transaction_temps(tmp_path)


def test_middle_stage_failure_rolls_back_staged_items(tmp_path: Path) -> None:
    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.STAGE: {2}}
    )
    plan = make_plan(
        tmp_path, {"A.opus": "X", "B.opus": "Y", "C.opus": "Z"}
    )

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLED_BACK
    _assert_originals(tmp_path, "A.opus", "B.opus", "C.opus")
    assert result.operations[0].rollback_state is RollbackState.SUCCEEDED
    assert not transaction_temps(tmp_path)


def test_stage_rollback_failure_is_reported_with_temp_location(
    tmp_path: Path,
) -> None:
    filesystem = InstrumentedFileSystem(
        failures={
            RenamePhase.STAGE: {2},
            RenamePhase.ROLLBACK_RESTORE: {1},
        }
    )
    plan = make_plan(tmp_path, {"A.opus": "X", "B.opus": "Y"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    first = result.operations[0]
    assert result.outcome is TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE
    assert first.rollback_state is RollbackState.FAILED
    assert first.rollback_error is not None
    assert first.final_location is FinalLocation.TEMPORARY
    assert first.final_path is not None and first.final_path.exists()


def test_post_rollback_identity_failure_is_not_reported_as_complete(
    tmp_path: Path,
) -> None:
    class PostRollbackMismatchFileSystem(InstrumentedFileSystem):
        corrupt_next_source_check = False

        def rename_no_replace(
            self, source: Path, destination: Path, *, phase: RenamePhase
        ) -> None:
            super().rename_no_replace(source, destination, phase=phase)
            if phase is RenamePhase.ROLLBACK_RESTORE:
                self.corrupt_next_source_check = True

        def capture_identity(self, path: Path):
            identity = super().capture_identity(path)
            if self.corrupt_next_source_check and path.name == "A.opus":
                self.corrupt_next_source_check = False
                return replace(identity, size=identity.size + 1)
            return identity

    filesystem = PostRollbackMismatchFileSystem(
        failures={RenamePhase.STAGE: {2}}
    )
    plan = make_plan(tmp_path, {"A.opus": "X", "B.opus": "Y"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE
    assert result.operations[0].rollback_state is RollbackState.FAILED
    assert result.operations[0].final_location is FinalLocation.SOURCE


def test_first_commit_failure_restores_all_staged_files(tmp_path: Path) -> None:
    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.COMMIT: {1}}
    )
    plan = make_plan(tmp_path, {"A.opus": "X", "B.opus": "Y"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLED_BACK
    _assert_originals(tmp_path, "A.opus", "B.opus")
    assert not transaction_temps(tmp_path)


def test_middle_commit_failure_restores_independent_files(tmp_path: Path) -> None:
    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.COMMIT: {2}}
    )
    plan = make_plan(
        tmp_path, {"A.opus": "X", "B.opus": "Y", "C.opus": "Z"}
    )

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLED_BACK
    _assert_originals(tmp_path, "A.opus", "B.opus", "C.opus")
    assert not transaction_temps(tmp_path)


def test_chain_rollback_after_commit_failure(tmp_path: Path) -> None:
    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.COMMIT: {2}}
    )
    plan = make_plan(tmp_path, {"A.opus": "B", "B.opus": "C"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLED_BACK
    _assert_originals(tmp_path, "A.opus", "B.opus")
    assert not (tmp_path / "C.opus").exists()
    assert not transaction_temps(tmp_path)


def test_cycle_rollback_after_commit_failure(tmp_path: Path) -> None:
    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.COMMIT: {3}}
    )
    plan = make_plan(
        tmp_path,
        {"A.opus": "B", "B.opus": "C", "C.opus": "A"},
    )

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLED_BACK
    _assert_originals(tmp_path, "A.opus", "B.opus", "C.opus")
    assert not transaction_temps(tmp_path)


def test_rollback_partial_failure_preserves_unresolved_locations(
    tmp_path: Path,
) -> None:
    filesystem = InstrumentedFileSystem(
        failures={
            RenamePhase.COMMIT: {2},
            RenamePhase.ROLLBACK_EVACUATE: {1},
        }
    )
    plan = make_plan(tmp_path, {"A.opus": "B", "B.opus": "A"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE
    assert result.operations[0].rollback_state is RollbackState.FAILED
    assert result.operations[0].final_location is FinalLocation.DESTINATION
    assert result.operations[1].rollback_state is RollbackState.FAILED
    assert result.operations[1].final_location is FinalLocation.TEMPORARY
    assert (tmp_path / "B.opus").read_bytes() == b"content:A.opus"


def test_rollback_never_overwrites_new_original_path_occupant(
    tmp_path: Path,
) -> None:
    def occupy_original(source: Path, destination: Path, count: int) -> None:
        if count == 1:
            destination.write_bytes(b"external occupant")

    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.COMMIT: {1}},
        hooks={RenamePhase.ROLLBACK_RESTORE: occupy_original},
    )
    plan = make_plan(tmp_path, {"A.opus": "X", "B.opus": "Y"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.FAILED_ROLLBACK_INCOMPLETE
    assert (tmp_path / "A.opus").read_bytes() == b"external occupant"
    assert result.operations[0].final_location is FinalLocation.TEMPORARY
    assert (tmp_path / "B.opus").read_bytes() == b"content:B.opus"
    assert result.operations[1].rollback_state is RollbackState.SUCCEEDED

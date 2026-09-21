from __future__ import annotations

from pathlib import Path

import pytest

from music_renamer_core import (
    CompensationState,
    FinalLocation,
    RenameExecutor,
    RenamePhase,
    TransactionOutcome,
    UndoExecutor,
    UndoOutcome,
)

from executor_helpers import InstrumentedFileSystem, make_plan, transaction_temps


def _successful_transaction(directory: Path, moves: dict[str, str]):
    result = RenameExecutor().execute(make_plan(directory, moves))
    assert result.outcome is TransactionOutcome.SUCCEEDED
    return result


def _assert_renamed_state(directory: Path, moves: dict[str, str]) -> None:
    for source_name, destination_stem in moves.items():
        destination = directory / f"{destination_stem}{Path(source_name).suffix}"
        assert destination.read_bytes() == f"content:{source_name}".encode()
    assert not transaction_temps(directory)


@pytest.mark.parametrize(
    ("phase", "failure_index"),
    [
        (RenamePhase.UNDO_STAGE, 1),
        (RenamePhase.UNDO_STAGE, 2),
        (RenamePhase.UNDO_RESTORE, 1),
        (RenamePhase.UNDO_RESTORE, 2),
    ],
    ids=["first-stage", "middle-stage", "first-restore", "middle-restore"],
)
def test_undo_failure_is_fully_compensated(
    tmp_path: Path, phase: RenamePhase, failure_index: int
) -> None:
    moves = {"A.opus": "X", "B.opus": "Y", "C.opus": "Z"}
    transaction = _successful_transaction(tmp_path, moves)
    filesystem = InstrumentedFileSystem(failures={phase: {failure_index}})

    result = UndoExecutor(filesystem=filesystem).undo(transaction)

    assert result.outcome is UndoOutcome.FAILED_RESTORED
    _assert_renamed_state(tmp_path, moves)
    assert any(operation.undo_error is not None for operation in result.operations)
    assert all(
        operation.final_location is FinalLocation.DESTINATION
        for operation in result.operations
    )


def test_chain_restore_failure_compensates_with_two_phases(tmp_path: Path) -> None:
    moves = {"A.opus": "B", "B.opus": "C"}
    transaction = _successful_transaction(tmp_path, moves)
    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.UNDO_RESTORE: {2}}
    )

    result = UndoExecutor(filesystem=filesystem).undo(transaction)

    assert result.outcome is UndoOutcome.FAILED_RESTORED
    _assert_renamed_state(tmp_path, moves)
    assert filesystem.counts[RenamePhase.UNDO_COMPENSATE_EVACUATE] == 1
    assert filesystem.counts[RenamePhase.UNDO_COMPENSATE_RESTORE] == 2


def test_cycle_restore_failure_compensates_with_two_phases(tmp_path: Path) -> None:
    moves = {"A.opus": "B", "B.opus": "C", "C.opus": "A"}
    transaction = _successful_transaction(tmp_path, moves)
    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.UNDO_RESTORE: {3}}
    )

    result = UndoExecutor(filesystem=filesystem).undo(transaction)

    assert result.outcome is UndoOutcome.FAILED_RESTORED
    _assert_renamed_state(tmp_path, moves)


def test_compensation_partial_failure_reports_temp_location(tmp_path: Path) -> None:
    moves = {"A.opus": "X", "B.opus": "Y"}
    transaction = _successful_transaction(tmp_path, moves)
    filesystem = InstrumentedFileSystem(
        failures={
            RenamePhase.UNDO_STAGE: {2},
            RenamePhase.UNDO_COMPENSATE_RESTORE: {1},
        }
    )

    result = UndoExecutor(filesystem=filesystem).undo(transaction)

    first = result.operations[0]
    assert result.outcome is UndoOutcome.FAILED_RESTORE_INCOMPLETE
    assert first.compensation_state is CompensationState.FAILED
    assert first.compensation_errors
    assert first.final_location is FinalLocation.TEMPORARY
    assert first.final_path is not None and first.final_path.exists()


def test_compensation_never_overwrites_unrelated_destination(tmp_path: Path) -> None:
    moves = {"A.opus": "X", "B.opus": "Y"}
    transaction = _successful_transaction(tmp_path, moves)

    def occupy_destination(source: Path, destination: Path, count: int) -> None:
        if count == 1:
            destination.write_bytes(b"unrelated")

    filesystem = InstrumentedFileSystem(
        failures={RenamePhase.UNDO_STAGE: {2}},
        hooks={RenamePhase.UNDO_COMPENSATE_RESTORE: occupy_destination},
    )

    result = UndoExecutor(filesystem=filesystem).undo(transaction)

    first = result.operations[0]
    assert result.outcome is UndoOutcome.FAILED_RESTORE_INCOMPLETE
    assert (tmp_path / "X.opus").read_bytes() == b"unrelated"
    assert first.final_location is FinalLocation.TEMPORARY
    assert first.final_path is not None
    assert first.final_path.read_bytes() == b"content:A.opus"

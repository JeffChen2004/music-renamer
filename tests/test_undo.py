from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from music_renamer_core import (
    FinalLocation,
    ForwardState,
    RenameExecutor,
    TransactionOutcome,
    UndoExecutor,
    UndoOutcome,
    UndoState,
    capture_file_identity,
)
from music_renamer_core.identity import identities_match

from executor_helpers import InstrumentedFileSystem, make_plan, transaction_temps


def _directory_state(directory: Path) -> dict[str, bytes]:
    return {
        entry.name: entry.read_bytes()
        for entry in directory.iterdir()
        if entry.is_file()
    }


def _execute(directory: Path, moves: dict[str, str]):
    plan = make_plan(directory, moves)
    identities = {
        item.source_path.name: capture_file_identity(item.source_path)
        for item in plan.items
    }
    result = RenameExecutor().execute(plan)
    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert all(
        operation.post_execution_identity is not None
        for operation in result.operations
        if operation.forward_state is ForwardState.COMMITTED
    )
    return result, identities


def _assert_undo_restored(
    directory: Path,
    moves: dict[str, str],
    identities,
) -> None:
    for source_name in moves:
        source = directory / source_name
        assert source.read_bytes() == f"content:{source_name}".encode()
        assert identities_match(identities[source_name], capture_file_identity(source))
    assert not transaction_temps(directory)


@pytest.mark.parametrize(
    ("source_name", "destination_stem"),
    [("source.opus", "renamed"), ("source.m4a", "renamed")],
)
def test_single_rename_can_be_undone(
    tmp_path: Path, source_name: str, destination_stem: str
) -> None:
    moves = {source_name: destination_stem}
    transaction, identities = _execute(tmp_path, moves)

    result = UndoExecutor().undo(transaction)

    assert result.outcome is UndoOutcome.SUCCEEDED
    assert result.transaction_id == transaction.transaction_id
    assert result.finished_at >= result.started_at
    assert result.operations[0].undo_state is UndoState.RESTORED
    assert result.operations[0].final_location is FinalLocation.SOURCE
    _assert_undo_restored(tmp_path, moves, identities)


def test_multiple_independent_unicode_renames_can_be_undone(tmp_path: Path) -> None:
    moves = {
        "one.opus": "Frédéric Chopin",
        "two.m4a": "夜に駆ける",
    }
    transaction, identities = _execute(tmp_path, moves)

    result = UndoExecutor().undo(transaction)

    assert result.outcome is UndoOutcome.SUCCEEDED
    _assert_undo_restored(tmp_path, moves, identities)


@pytest.mark.parametrize(
    "moves",
    [
        {"A.opus": "B", "B.opus": "C"},
        {"A.opus": "B", "B.opus": "A"},
        {"A.opus": "B", "B.opus": "C", "C.opus": "A"},
        {"A.opus": "B", "B.opus": "A", "C.opus": "D"},
    ],
    ids=["chain", "swap", "three-cycle", "mixed"],
)
def test_dependency_batch_can_be_undone(
    tmp_path: Path, moves: dict[str, str]
) -> None:
    transaction, identities = _execute(tmp_path, moves)

    result = UndoExecutor().undo(transaction)

    assert result.outcome is UndoOutcome.SUCCEEDED
    _assert_undo_restored(tmp_path, moves, identities)


def test_case_only_rename_can_be_undone(tmp_path: Path) -> None:
    moves = {"song.opus": "Song"}
    transaction, identities = _execute(tmp_path, moves)

    result = UndoExecutor().undo(transaction)

    names = {entry.name for entry in tmp_path.iterdir()}
    assert result.outcome is UndoOutcome.SUCCEEDED
    assert "song.opus" in names
    assert "Song.opus" not in names
    _assert_undo_restored(tmp_path, moves, identities)


def test_batch_with_unchanged_item_undoes_only_committed_item(tmp_path: Path) -> None:
    moves = {"same.opus": "same", "source.m4a": "target"}
    transaction, identities = _execute(tmp_path, moves)

    result = UndoExecutor().undo(transaction)

    assert result.outcome is UndoOutcome.SUCCEEDED
    assert result.operations[0].undo_state is UndoState.NOT_APPLICABLE
    assert result.operations[1].undo_state is UndoState.RESTORED
    _assert_undo_restored(tmp_path, moves, identities)


def test_non_successful_transaction_is_rejected_without_mutation(
    tmp_path: Path,
) -> None:
    transaction, _ = _execute(tmp_path, {"source.opus": "target"})
    transaction = replace(transaction, outcome=TransactionOutcome.NO_OP)
    filesystem = InstrumentedFileSystem()
    before = _directory_state(tmp_path)

    result = UndoExecutor(filesystem=filesystem).undo(transaction)

    assert result.outcome is UndoOutcome.PREFLIGHT_REJECTED
    assert filesystem.calls == []
    assert _directory_state(tmp_path) == before


@pytest.mark.parametrize("change", ["missing", "modified", "replaced"])
def test_changed_destination_is_rejected_without_mutation(
    tmp_path: Path, change: str
) -> None:
    transaction, _ = _execute(tmp_path, {"source.opus": "target"})
    destination = tmp_path / "target.opus"
    if change == "missing":
        destination.unlink()
    elif change == "modified":
        destination.write_bytes(b"externally modified content")
    else:
        destination.unlink()
        destination.write_bytes(b"content:source.opus")
    filesystem = InstrumentedFileSystem()
    before = _directory_state(tmp_path)

    result = UndoExecutor(filesystem=filesystem).undo(transaction)

    assert result.outcome is UndoOutcome.PREFLIGHT_REJECTED
    assert filesystem.calls == []
    assert _directory_state(tmp_path) == before


def test_unrelated_original_source_occupant_rejects_without_overwrite(
    tmp_path: Path,
) -> None:
    transaction, _ = _execute(tmp_path, {"source.opus": "target"})
    source = tmp_path / "source.opus"
    source.write_bytes(b"unrelated")
    filesystem = InstrumentedFileSystem()
    before = _directory_state(tmp_path)

    result = UndoExecutor(filesystem=filesystem).undo(transaction)

    assert result.outcome is UndoOutcome.PREFLIGHT_REJECTED
    assert filesystem.calls == []
    assert _directory_state(tmp_path) == before
    assert source.read_bytes() == b"unrelated"


def test_malformed_transaction_is_rejected_without_mutation(tmp_path: Path) -> None:
    transaction, _ = _execute(tmp_path, {"source.opus": "target"})
    malformed_operation = replace(
        transaction.operations[0], post_execution_identity=None
    )
    malformed = replace(transaction, operations=(malformed_operation,))
    filesystem = InstrumentedFileSystem()
    before = _directory_state(tmp_path)

    result = UndoExecutor(filesystem=filesystem).undo(malformed)

    assert result.outcome is UndoOutcome.PREFLIGHT_REJECTED
    assert filesystem.calls == []
    assert _directory_state(tmp_path) == before


def test_successful_transaction_cannot_be_undone_twice(tmp_path: Path) -> None:
    transaction, _ = _execute(tmp_path, {"source.opus": "target"})
    filesystem = InstrumentedFileSystem()
    executor = UndoExecutor(filesystem=filesystem)

    first = executor.undo(transaction)
    call_count = len(filesystem.calls)
    before = _directory_state(tmp_path)
    second = executor.undo(transaction)

    assert first.outcome is UndoOutcome.SUCCEEDED
    assert second.outcome is UndoOutcome.PREFLIGHT_REJECTED
    assert second.preflight_issues[0].code == "transaction_already_undone"
    assert len(filesystem.calls) == call_count
    assert _directory_state(tmp_path) == before

    fresh_filesystem = InstrumentedFileSystem()
    fresh_attempt = UndoExecutor(filesystem=fresh_filesystem).undo(transaction)
    assert fresh_attempt.outcome is UndoOutcome.PREFLIGHT_REJECTED
    assert fresh_filesystem.calls == []

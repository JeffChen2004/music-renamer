import errno
from pathlib import Path

from music_renamer_core import (
    FinalLocation,
    ForwardState,
    RenameExecutor,
    RenamePhase,
    RenamePlanner,
    RenameStatus,
    TrackMetadata,
    TransactionOutcome,
)

from executor_helpers import (
    InstrumentedFileSystem,
    MappingReader,
    make_plan,
    transaction_temps,
)


def test_invalid_preflight_causes_zero_mutation(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, {"source.opus": "target"})
    (tmp_path / "source.opus").unlink()
    filesystem = InstrumentedFileSystem()

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.PREFLIGHT_REJECTED
    assert filesystem.calls == []


def test_plan_error_causes_zero_mutation(tmp_path: Path) -> None:
    missing = tmp_path / "missing.opus"
    plan = RenamePlanner(
        template="{title}", reader=MappingReader({missing.name: "target"})
    ).plan([missing])
    filesystem = InstrumentedFileSystem()

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.PREFLIGHT_REJECTED
    assert filesystem.calls == []


def test_all_unchanged_is_no_op(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, {"same.opus": "same"})
    filesystem = InstrumentedFileSystem()

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.NO_OP
    assert result.operations[0].forward_state is ForwardState.NOT_APPLICABLE
    assert filesystem.calls == []


def test_warning_requires_explicit_acknowledgement(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, {"source.opus": "target?"})
    assert plan.items[0].status is RenameStatus.WARNING
    filesystem = InstrumentedFileSystem()

    rejected = RenameExecutor(filesystem=filesystem).execute(plan)
    accepted = RenameExecutor(filesystem=filesystem).execute(
        plan, allow_warnings=True
    )

    assert rejected.outcome is TransactionOutcome.PREFLIGHT_REJECTED
    assert accepted.outcome is TransactionOutcome.SUCCEEDED
    assert (tmp_path / "target_.opus").read_bytes() == b"content:source.opus"


def test_single_opus_rename(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, {"source.opus": "renamed"})

    result = RenameExecutor().execute(plan)

    operation = result.operations[0]
    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert result.plan_id == plan.plan_id
    assert result.transaction_id is not None
    assert result.finished_at >= result.started_at
    assert operation.forward_state is ForwardState.COMMITTED
    assert operation.final_location is FinalLocation.DESTINATION
    assert (tmp_path / "renamed.opus").read_bytes() == b"content:source.opus"
    assert not transaction_temps(tmp_path)


def test_single_m4a_rename(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, {"source.m4a": "renamed"})

    result = RenameExecutor().execute(plan)

    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert (tmp_path / "renamed.m4a").read_bytes() == b"content:source.m4a"
    assert not transaction_temps(tmp_path)


def test_multiple_independent_and_unicode_renames(tmp_path: Path) -> None:
    plan = make_plan(
        tmp_path,
        {"one.opus": "Frédéric Chopin", "two.opus": "夜に駆ける"},
    )

    result = RenameExecutor().execute(plan)

    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert (tmp_path / "Frédéric Chopin.opus").read_bytes() == b"content:one.opus"
    assert (tmp_path / "夜に駆ける.opus").read_bytes() == b"content:two.opus"
    assert not transaction_temps(tmp_path)


def test_case_only_rename(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, {"song.opus": "Song"})

    result = RenameExecutor().execute(plan)

    names = {entry.name for entry in tmp_path.iterdir()}
    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert "Song.opus" in names
    assert "song.opus" not in names
    assert (tmp_path / "Song.opus").read_bytes() == b"content:song.opus"
    assert not transaction_temps(tmp_path)


def test_chain_moves_each_identity_to_expected_destination(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, {"A.opus": "B", "B.opus": "C"})

    result = RenameExecutor().execute(plan)

    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert (tmp_path / "B.opus").read_bytes() == b"content:A.opus"
    assert (tmp_path / "C.opus").read_bytes() == b"content:B.opus"
    assert not transaction_temps(tmp_path)


def test_swap_moves_each_identity_to_expected_destination(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, {"A.opus": "B", "B.opus": "A"})

    result = RenameExecutor().execute(plan)

    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert (tmp_path / "A.opus").read_bytes() == b"content:B.opus"
    assert (tmp_path / "B.opus").read_bytes() == b"content:A.opus"


def test_three_item_cycle(tmp_path: Path) -> None:
    plan = make_plan(
        tmp_path,
        {"A.opus": "B", "B.opus": "C", "C.opus": "A"},
    )

    result = RenameExecutor().execute(plan)

    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert (tmp_path / "A.opus").read_bytes() == b"content:C.opus"
    assert (tmp_path / "B.opus").read_bytes() == b"content:A.opus"
    assert (tmp_path / "C.opus").read_bytes() == b"content:B.opus"


def test_independent_and_cycle_mixed_batch(tmp_path: Path) -> None:
    plan = make_plan(
        tmp_path,
        {"A.opus": "B", "B.opus": "A", "C.opus": "D"},
    )

    result = RenameExecutor().execute(plan)

    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert (tmp_path / "A.opus").read_bytes() == b"content:B.opus"
    assert (tmp_path / "B.opus").read_bytes() == b"content:A.opus"
    assert (tmp_path / "D.opus").read_bytes() == b"content:C.opus"
    assert not transaction_temps(tmp_path)


def test_temp_collision_selects_another_name(tmp_path: Path) -> None:
    class CollisionFileSystem(InstrumentedFileSystem):
        collided = False

        def entry_exists(self, path: Path) -> bool:
            if path.name.startswith(".music-renamer-") and not self.collided:
                self.collided = True
                return True
            return super().entry_exists(path)

    filesystem = CollisionFileSystem()
    plan = make_plan(tmp_path, {"source.opus": "target"})

    result = RenameExecutor(filesystem=filesystem).execute(plan)

    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert result.operations[0].temporary_path is not None
    assert result.operations[0].temporary_path.name.endswith("-1.tmp")
    assert not transaction_temps(tmp_path)


def test_no_overwrite_primitive_preserves_both_files(tmp_path: Path) -> None:
    source = tmp_path / "source.opus"
    destination = tmp_path / "destination.opus"
    source.write_bytes(b"source")
    destination.write_bytes(b"destination")
    filesystem = InstrumentedFileSystem()

    try:
        filesystem.rename_no_replace(
            source, destination, phase=RenamePhase.COMMIT
        )
    except FileExistsError as exc:
        assert exc.errno == errno.EEXIST
    else:
        raise AssertionError("rename_no_replace overwrote an existing file")

    assert source.read_bytes() == b"source"
    assert destination.read_bytes() == b"destination"

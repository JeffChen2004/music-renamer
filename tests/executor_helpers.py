from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

from music_renamer_core import (
    ExecutionResult,
    FileIdentitySnapshot,
    FinalLocation,
    ForwardState,
    LocalFileSystem,
    RenameOperationResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    RollbackState,
    TransactionOutcome,
    RenamePhase,
    RenamePlanner,
    TrackMetadata,
)


class MappingReader:
    def __init__(self, destinations: dict[str, str]) -> None:
        self.destinations = destinations

    def read(self, path: str | Path) -> TrackMetadata:
        return TrackMetadata(title=self.destinations[Path(path).name])


def make_plan(directory: Path, moves: dict[str, str]):
    paths = []
    for source_name in moves:
        path = directory / source_name
        path.write_bytes(f"content:{source_name}".encode())
        paths.append(path)
    return RenamePlanner(
        template="{title}", reader=MappingReader(moves)
    ).plan(paths)


class InstrumentedFileSystem(LocalFileSystem):
    def __init__(
        self,
        *,
        failures: dict[RenamePhase, set[int]] | None = None,
        hooks: dict[RenamePhase, Callable[[Path, Path, int], None]] | None = None,
    ) -> None:
        self.failures = failures or {}
        self.hooks = hooks or {}
        self.counts: dict[RenamePhase, int] = defaultdict(int)
        self.calls: list[tuple[RenamePhase, Path, Path]] = []

    def rename_no_replace(
        self, source: Path, destination: Path, *, phase: RenamePhase
    ) -> None:
        self.counts[phase] += 1
        count = self.counts[phase]
        self.calls.append((phase, source, destination))
        hook = self.hooks.get(phase)
        if hook is not None:
            hook(source, destination, count)
        if count in self.failures.get(phase, set()):
            raise PermissionError(f"Injected {phase.value} failure #{count}")
        super().rename_no_replace(source, destination, phase=phase)


def transaction_temps(directory: Path) -> list[Path]:
    return list(directory.glob(".music-renamer-*.tmp"))


def successful_execution(plan: RenamePlan) -> ExecutionResult:
    """Build a confirmed one-file result for GUI policy tests without moving files."""
    (item,) = plan.items
    now = datetime.now(timezone.utc)
    operation = RenameOperationResult(
        item_id=item.item_id,
        source_path=item.source_path,
        temporary_path=item.source_path.with_name(".music-renamer-test.tmp"),
        destination_path=item.destination_path,
        forward_state=ForwardState.COMMITTED,
        forward_error=None,
        rollback_state=RollbackState.NOT_NEEDED,
        rollback_error=None,
        final_location=FinalLocation.DESTINATION,
        final_path=item.destination_path,
        post_execution_identity=FileIdentitySnapshot(1, 2, 3, 4),
    )
    return ExecutionResult(uuid4(), plan.plan_id, now, now, TransactionOutcome.SUCCEEDED, (operation,))


def sample_execution(folder: Path) -> ExecutionResult:
    item = RenamePlanItem(
        source_path=folder / "old.opus",
        destination_path=folder / "new.opus",
        metadata=None,
        status=RenameStatus.READY,
    )
    return successful_execution(RenamePlan((item,)))

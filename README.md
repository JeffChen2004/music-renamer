# Music Renamer

Music Renamer Core v0.2.0 reads embedded metadata from Opus and M4A files,
builds identity-aware rename plans, and can execute an explicitly approved
plan with a two-phase rename, best-effort rollback, and same-session Undo. It
never edits embedded metadata or audio contents.

An optional PySide6 desktop GUI can scan one folder, build a background rename
preview, confirm and safely execute the current plan, and Undo the latest
successful rename during the same application session.

The compatibility contract is documented in
[`docs/downloader-metadata-schema.md`](docs/downloader-metadata-schema.md).
The core does not import or otherwise depend on the Downloader project.

## Current capabilities

- Reads embedded metadata from `.opus` and `.m4a` files through Mutagen and
  normalizes both containers to the same `TrackMetadata` model.
- Produces metadata-aware, absolute-path `RenamePlan` values with Windows-safe
  filename sanitization, collision detection, and source identity snapshots.
- Provides read-only preflight validation immediately before mutation.
- Handles independent, chain, swap, cycle, and case-only rename batches with a
  same-directory two-phase filesystem rename.
- Uses no-overwrite rename operations and reports best-effort rollback results
  when execution fails.
- Supports identity-checked, same-session Undo with best-effort compensation.
- Is integration-tested against real Downloader-generated Opus and M4A files,
  including normalized metadata, embedded JPEG covers, and content hashes.
- Provides an optional PySide6 GUI with non-recursive folder discovery,
  read-only preview, safe Rename confirmation, and same-session Undo.

## Current limitations

- Filesystem mutation is Windows-only and limited to same-directory,
  same-filesystem operations.
- There is no overwrite mode, symlink support, or Windows reparse-point support.
- Undo history and transaction records are not persisted. There is no journal,
  process-restart Undo, or crash recovery.
- Runtime identity uses device/file IDs when available plus size and nanosecond
  modification time; SHA-256 identity mode is not implemented.
- A batch is transaction-like, not an atomic or ACID filesystem transaction.
  Rollback and Undo compensation are best-effort and can be incomplete.
- GUI folder discovery is non-recursive. The GUI does not yet correct metadata,
  persist Undo history, or provide crash recovery.

## Not implemented

- Metadata quality evaluation
- Filename fallback parsing
- YouTube lookup
- AI-based metadata resolution
- Direct integration with the YouTube Audio Downloader

## Public application API

Application and future UI layers can import planning models and
`RenamePlanner`, call the read-only `preflight`, execute an approved plan with
`RenameExecutor`, and pass a successful `ExecutionResult` to `UndoExecutor`.
Execution and Undo return immutable structured result models; callers do not
need container-specific metadata tags or internal movement helpers.

## Install and test

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -e ".[test]"
.venv\Scripts\python -m pytest
```

Install and run the optional GUI with:

```powershell
.venv\Scripts\python -m pip install -e ".[gui]"
.venv\Scripts\python -m music_renamer_gui
```

## Dry-run example

```python
from pathlib import Path

from music_renamer_core import RenamePlanner

planner = RenamePlanner(template="{artist} - {title}")
plan = planner.plan(
    [Path(r"D:\Music\abc.opus"), Path(r"D:\Music\xyz.m4a")]
)

for item in plan.items:
    print(item.status.value, item.source_path, "->", item.destination_path)
    print("metadata:", item.metadata)
    print("warnings:", item.warnings)
    print("errors:", item.errors)
```

For metadata containing `artist="YOASOBI"` and `title="アイドル"`, the first
planned path is `D:\Music\YOASOBI - アイドル.opus`. The `.opus` extension is
preserved, and no filesystem rename is performed.

## Inspect normalized metadata

The development inspector uses the same `MutagenMetadataReader` as the core:

```powershell
.venv\Scripts\python -m music_renamer_core.inspect_metadata `
    "test_samples\format-774.opus"
```

It prints every `TrackMetadata` field and displays absent values as `None`.
The ignored `test_samples/` directory can also be used for the optional
real-world integration tests.

## Identity-aware planning and preflight

Each plan contains absolute source/destination paths, UTC creation time, stable
plan/item IDs, and a source identity snapshot based on device ID, file ID,
size, and nanosecond modification time. Planning also classifies independent,
chain, cycle, and case-only rename dependencies.

Use the read-only preflight immediately before a future execution step:

```python
from music_renamer_core import preflight

result = preflight(plan)
if not result.is_valid:
    for issue in result.issues:
        print(issue.code, issue.path, issue.message)
```

Preflight never changes the filesystem.

## Two-phase execution

`RenameExecutor` always reruns formal preflight, stages every actionable source
to a unique same-directory transaction temp, and only then moves those temps
to their planned destinations:

```python
from music_renamer_core import RenameExecutor, TransactionOutcome

result = RenameExecutor().execute(plan, allow_warnings=False)
if result.outcome is not TransactionOutcome.SUCCEEDED:
    for operation in result.operations:
        print(operation.forward_error, operation.rollback_error)
```

Warnings require explicit acknowledgement with `allow_warnings=True`.
Unchanged items are no-ops. Any invalid preflight rejects the whole batch with
zero mutations.

The executor uses Windows `os.rename` behavior, which rejects an existing
destination, and never uses overwrite semantics. Filesystem state can still
change concurrently, so no-replace errors are recorded and trigger
best-effort compensation. A multi-file batch is transaction-like, not an
atomic, ACID, guaranteed-rollback, or crash-safe filesystem transaction.

## Same-session Undo

Only an `ExecutionResult` whose outcome is `SUCCEEDED` is eligible for Undo.
The same `UndoExecutor` instance remembers successful Undo operations during
the current process, while filesystem identity and path validation also make a
second attempt safe to reject:

```python
from music_renamer_core import UndoExecutor, UndoOutcome

undo_executor = UndoExecutor()
undo_result = undo_executor.undo(result)
if undo_result.outcome is not UndoOutcome.SUCCEEDED:
    for issue in undo_result.preflight_issues:
        print(issue.code, issue.path, issue.message)
```

Undo first verifies the complete batch without mutation. Every recorded
destination must still be the same regular file captured after execution, and
every original source path must either be vacant or be a valid dependency of
that transaction. External modification, replacement, removal, or an unrelated
source-path occupant rejects the entire Undo operation.

Accepted batches use a reverse two-phase movement: destinations move to unique
same-directory Undo temps, then those temps move to the original sources. All
movements use the same no-overwrite primitive as forward execution. If Undo
fails, best-effort two-phase compensation attempts to restore the filesystem to
the successful-renamed state and reports whether that restoration was complete.

Undo exists only in the current process/session. There is no persistent Undo
history, transaction journal, process-restart Undo, or crash recovery. Rename,
rollback, Undo, and Undo compensation remain transaction-like multi-file
operations rather than atomic or ACID filesystem transactions. Compensation is
best-effort, and external filesystem changes can cause Undo rejection or an
incomplete restoration result.

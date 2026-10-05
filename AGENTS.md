# Music Renamer Repository Guidance

## Project context

Before planning or implementing substantial changes, read:

- `docs/current-state.md`
- relevant architecture / contract documentation

`docs/current-state.md` is a concise snapshot of the current project state.
It is not more authoritative than this `AGENTS.md`, explicit contracts,
source code, or tests.

If the snapshot is stale or conflicts with the repository, report the
discrepancy instead of silently assuming it is correct.

## Architecture

- Music Renamer has a reusable Core and a GUI orchestration layer.
- Core owns metadata interpretation, context and template semantics, planning, preflight, filesystem mutation, and Undo safety.
- GUI code orchestrates Core behavior; do not duplicate Core safety or naming logic in the GUI.
- Preserve responsibility boundaries rather than the exact current module or class layout.
- Extend existing Core abstractions instead of bypassing them with GUI- or task-specific safety logic.
- Preserve the distinction between resolved values and their provenance where provenance is exposed.

## Filesystem safety

- Planning and preflight must remain non-mutating.
- Invalid preflight must reject the complete batch before the first filesystem move.
- No forward, rollback, Undo, or compensation move may replace an unrelated existing filesystem entry.
- Filename operations must not modify audio contents or embedded metadata.
- Preserve the source audio extension. Do not enable cross-directory or cross-filesystem mutation without explicitly redesigning and testing the safety model.
- Do not weaken identity validation; filesystem changes after planning remain safety-relevant.
- Warning items require explicit acknowledgement before execution.
- Preserve batch-level conflict and collision validation.
- Unsupported symlinks, Windows reparse points, and other non-regular sources must not enter mutation.
- Candidate discovery must not replace Core safety validation.

## Rename, Undo, and recovery

- Rename execution must preserve dependency-safe, identity-aware, no-overwrite behavior.
- Undo must validate the complete recorded transaction against current filesystem state before its first mutation.
- Undo must preserve identity validation, no-overwrite behavior, and safe restoration of the recorded transaction.
- A rejected Undo must perform no mutation.
- Rollback and Undo compensation are best-effort; do not describe them as atomic, ACID, guaranteed rollback, or crash recovery.
- If recovery is incomplete, report that truthfully and report each affected file's verified final location, or explicitly mark it missing or unknown.
- Execution and Undo outcomes must distinguish materially different states such as success, rejection, restored failure, incomplete recovery, and unknown location where applicable.

## GUI concurrency

- Potentially blocking work must remain off the GUI event loop when the existing architecture treats it as background work.
- Background results must be accepted only when they still belong to the current inputs and active operation.
- Obsolete or mismatched background results must not update newer GUI state or authorize mutation.

## Packaging

- Core imports and use must remain independent of optional GUI and test dependencies.
- Downloader compatibility remains contract-based; Core must not import or require Downloader source code.

## Windows semantics

- Preserve Windows-safe no-replace, case-insensitive path, and filesystem identity semantics.
- Do not weaken correctness requirements merely to hide platform-specific failures.

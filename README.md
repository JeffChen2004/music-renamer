# Music Renamer Core

Music Renamer Core v0.2a reads embedded metadata from Opus and M4A files and
builds identity-aware, non-destructive rename plans. It does not rename files
or edit their metadata.

The compatibility contract is documented in
[`docs/downloader-metadata-schema.md`](docs/downloader-metadata-schema.md).
The core does not import or otherwise depend on the Downloader project.

## Install and test

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -e ".[test]"
.venv\Scripts\python -m pytest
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

Preflight never changes the filesystem. Rename execution, rollback, and undo
are intentionally outside the v0.2a scope.

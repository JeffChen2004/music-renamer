# Music Renamer Core

Music Renamer Core v0.1 reads embedded metadata from Opus and M4A files and
builds safe, non-destructive rename plans. It does not rename files or edit
their metadata.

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

"""Development CLI for inspecting normalized embedded audio metadata."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

from .metadata import MetadataReadError, MutagenMetadataReader
from .models import TrackMetadata


_FIELD_GROUPS = (
    ("title", "artist", "album", "track_number", "date"),
    ("youtube_id", "source_url"),
    ("playlist_title", "playlist_index", "playlist_id"),
    (
        "source_format_id",
        "source_codec",
        "source_abr",
        "source_client",
        "source_quality",
    ),
    ("download_date",),
)


def format_metadata(metadata: TrackMetadata) -> str:
    """Format every normalized field, including fields whose value is None."""

    groups = [
        "\n".join(f"{field} = {getattr(metadata, field)}" for field in group)
        for group in _FIELD_GROUPS
    ]
    return "\n\n".join(groups)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect normalized Opus or M4A embedded metadata."
    )
    parser.add_argument("path", type=Path, help="Path to an .opus or .m4a file")
    args = parser.parse_args(argv)

    try:
        metadata = MutagenMetadataReader().read(args.path)
    except MetadataReadError as exc:
        parser.exit(1, f"error: {exc}\n")

    print(format_metadata(metadata))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


"""Container-independent data models used by the renamer core."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path


@dataclass(frozen=True, slots=True)
class TrackMetadata:
    """Normalized metadata, independent of the source audio container."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    track_number: str | None = None
    date: str | None = None
    youtube_id: str | None = None
    source_url: str | None = None
    playlist_title: str | None = None
    playlist_index: str | None = None
    playlist_id: str | None = None
    source_format_id: str | None = None
    source_codec: str | None = None
    source_abr: str | None = None
    source_client: str | None = None
    source_quality: str | None = None
    download_date: str | None = None

    def template_values(self) -> dict[str, str | None]:
        """Return all current fields for template rendering."""

        return asdict(self)


class RenameStatus(str, Enum):
    READY = "ready"
    WARNING = "warning"
    ERROR = "error"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class RenamePlanItem:
    source_path: Path
    destination_path: Path | None
    metadata: TrackMetadata | None
    status: RenameStatus
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RenamePlan:
    """A dry-run result. It deliberately has no execute/apply method."""

    items: tuple[RenamePlanItem, ...]

    @property
    def is_safe(self) -> bool:
        return all(item.status is not RenameStatus.ERROR for item in self.items)


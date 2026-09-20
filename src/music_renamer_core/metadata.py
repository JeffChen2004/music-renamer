"""Read Mutagen tags and normalize container-specific keys."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus

from .models import TrackMetadata


class MetadataReadError(Exception):
    """Raised when a supported file cannot be read by Mutagen."""


class UnsupportedAudioFormatError(MetadataReadError):
    """Raised when the source is not an Opus or M4A file."""


_OPUS_FIELDS = {
    "title": "TITLE",
    "artist": "ARTIST",
    "album": "ALBUM",
    "track_number": "TRACKNUMBER",
    "date": "DATE",
    "youtube_id": "YOUTUBE_ID",
    "source_url": "SOURCE_URL",
    "playlist_title": "PLAYLIST_TITLE",
    "playlist_index": "PLAYLIST_INDEX",
    "playlist_id": "PLAYLIST_ID",
    "source_format_id": "SOURCE_FORMAT_ID",
    "source_codec": "SOURCE_CODEC",
    "source_abr": "SOURCE_ABR",
    "source_client": "SOURCE_CLIENT",
    "source_quality": "SOURCE_QUALITY",
    "download_date": "DOWNLOAD_DATE",
}

_M4A_FIELDS = {
    "title": "©nam",
    "artist": "©ART",
    "album": "©alb",
    "track_number": "trkn",
    "date": "©day",
    "youtube_id": "----:com.apple.iTunes:YOUTUBE_ID",
    "source_url": "----:com.apple.iTunes:SOURCE_URL",
    "playlist_title": "----:com.apple.iTunes:PLAYLIST_TITLE",
    "playlist_index": "----:com.apple.iTunes:PLAYLIST_INDEX",
    "playlist_id": "----:com.apple.iTunes:PLAYLIST_ID",
    "source_format_id": "----:com.apple.iTunes:SOURCE_FORMAT_ID",
    "source_codec": "----:com.apple.iTunes:SOURCE_CODEC",
    "source_abr": "----:com.apple.iTunes:SOURCE_ABR",
    "source_client": "----:com.apple.iTunes:SOURCE_CLIENT",
    "source_quality": "----:com.apple.iTunes:SOURCE_QUALITY",
    "download_date": "----:com.apple.iTunes:DOWNLOAD_DATE",
}


def _decode_scalar(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        text = value.decode("utf-8", errors="replace")
    else:
        text = str(value)
    return text if text != "" else None


def _first_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        return _first_text(value[0])
    return _decode_scalar(value)


def _m4a_track_number(value: Any) -> str | None:
    """Normalize Mutagen's ``[(track, total)]`` MP4 representation."""

    if isinstance(value, (list, tuple)) and value:
        first = value[0]
        if isinstance(first, (list, tuple)) and first:
            return _decode_scalar(first[0])
    return _first_text(value)


def normalize_opus_tags(tags: Mapping[str, Any] | None) -> TrackMetadata:
    """Normalize OggOpus/Vorbis comments without cleaning their values."""

    if not tags:
        return TrackMetadata()
    case_insensitive = {str(key).upper(): value for key, value in tags.items()}
    values = {
        field: _first_text(case_insensitive.get(tag))
        for field, tag in _OPUS_FIELDS.items()
    }
    return TrackMetadata(**values)


def normalize_m4a_tags(tags: Mapping[str, Any] | None) -> TrackMetadata:
    """Normalize MP4 atoms, including UTF-8 freeform atom byte values."""

    tags = tags or {}
    values = {
        field: (
            _m4a_track_number(tags.get(tag))
            if field == "track_number"
            else _first_text(tags.get(tag))
        )
        for field, tag in _M4A_FIELDS.items()
    }
    return TrackMetadata(**values)


class MutagenMetadataReader:
    """Read supported files and expose only normalized metadata."""

    def read(self, path: str | Path) -> TrackMetadata:
        source = Path(path)
        suffix = source.suffix.lower()
        try:
            if suffix == ".opus":
                audio = OggOpus(source)
                return normalize_opus_tags(audio.tags)
            if suffix == ".m4a":
                audio = MP4(source)
                return normalize_m4a_tags(audio.tags)
        except Exception as exc:
            raise MetadataReadError(f"Unable to read metadata from {source}: {exc}") from exc

        raise UnsupportedAudioFormatError(
            f"Unsupported audio format {source.suffix!r}; expected .opus or .m4a"
        )


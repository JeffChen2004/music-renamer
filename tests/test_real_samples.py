"""Optional integration tests for ignored, real Downloader output samples."""

from __future__ import annotations

import base64
import hashlib
import shutil
from pathlib import Path

import pytest
from mutagen.flac import Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    MutagenMetadataReader,
    RenameExecutor,
    RenamePlanner,
    RenameStatus,
    TrackMetadata,
    TransactionOutcome,
    UndoExecutor,
    UndoOutcome,
)


SAMPLE_DIRECTORY = Path(__file__).parents[1] / "test_samples"
TITLE = "Nocturne No. 2 in E flat Major, Op. 9,2"
COMMON_VALUES = {
    "title": TITLE,
    "artist": "Frédéric Chopin",
    "album": "Chopin",
    "date": "20090817",
    "youtube_id": "bVeOdm-29pU",
    "source_url": "https://www.youtube.com/watch?v=bVeOdm-29pU",
    "source_client": "web_music",
    "download_date": "2026-09-19",
}
SAMPLES = {
    "774": {
        "suffix": ".opus",
        "sha256": "8950670D0429EE89C7558EF1CBD35A7C77B8A295351A288AE9D8AF18FF7E65B9",
        "source_codec": "opus",
        "source_abr": "269.233",
        "source_quality": "Premium Opus",
    },
    "141": {
        "suffix": ".m4a",
        "sha256": "A9A3C09D40AA7E81C20867B34C807BC4EF5AA79904B043BD38BE08D23E263810",
        "source_codec": "aac",
        "source_abr": "257.556",
        "source_quality": "Premium AAC",
    },
}


def _sample_path(format_id: str) -> Path:
    details = SAMPLES[format_id]
    short_name = SAMPLE_DIRECTORY / f"format-{format_id}{details['suffix']}"
    candidates = [short_name] if short_name.is_file() else list(
        SAMPLE_DIRECTORY.glob(f"*format-{format_id}*{details['suffix']}")
    )
    if len(candidates) != 1:
        pytest.skip(f"Real format-{format_id} sample is not available")
    return candidates[0]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _expected_metadata(format_id: str) -> TrackMetadata:
    details = SAMPLES[format_id]
    return TrackMetadata(
        **COMMON_VALUES,
        source_format_id=format_id,
        source_codec=details["source_codec"],
        source_abr=details["source_abr"],
        source_quality=details["source_quality"],
    )


def _cover_bytes(path: Path, format_id: str) -> bytes:
    if format_id == "774":
        return base64.b64decode(OggOpus(path).tags["METADATA_BLOCK_PICTURE"][0])
    return bytes(MP4(path).tags["covr"][0])


@pytest.mark.parametrize("format_id", ["774", "141"])
def test_real_downloader_sample_normalization_and_dry_run(format_id: str) -> None:
    path = _sample_path(format_id)
    expected_hash = SAMPLES[format_id]["sha256"]
    assert _sha256(path) == expected_hash

    metadata = MutagenMetadataReader().read(path)
    assert metadata == _expected_metadata(format_id)

    item = RenamePlanner().plan([path]).items[0]
    assert item.status is RenameStatus.READY
    assert item.destination_path == path.with_name(
        f"Frédéric Chopin - {TITLE}{path.suffix}"
    )
    assert path.exists()
    assert not item.destination_path.exists()
    assert _sha256(path) == expected_hash


def test_real_samples_normalize_common_fields_identically() -> None:
    reader = MutagenMetadataReader()
    opus = reader.read(_sample_path("774")).template_values()
    m4a = reader.read(_sample_path("141")).template_values()
    differing_fields = {
        "source_format_id",
        "source_codec",
        "source_abr",
        "source_quality",
    }

    assert {
        key: value for key, value in opus.items() if key not in differing_fields
    } == {key: value for key, value in m4a.items() if key not in differing_fields}


def test_real_samples_have_expected_physical_tags_and_jpeg_covers() -> None:
    opus = OggOpus(_sample_path("774"))
    m4a = MP4(_sample_path("141"))

    assert opus.tags["TITLE"] == [TITLE]
    assert opus.tags["ARTIST"] == ["Frédéric Chopin"]
    assert opus.tags["ALBUM"] == ["Chopin"]
    assert opus.tags["DATE"] == ["20090817"]
    assert opus.tags["YOUTUBE_ID"] == ["bVeOdm-29pU"]
    assert opus.tags["SOURCE_FORMAT_ID"] == ["774"]

    assert m4a.tags["©nam"] == [TITLE]
    assert m4a.tags["©ART"] == ["Frédéric Chopin"]
    assert m4a.tags["©alb"] == ["Chopin"]
    assert m4a.tags["©day"] == ["20090817"]
    assert bytes(m4a.tags["----:com.apple.iTunes:YOUTUBE_ID"][0]) == b"bVeOdm-29pU"
    assert bytes(m4a.tags["----:com.apple.iTunes:SOURCE_FORMAT_ID"][0]) == b"141"

    opus_picture = Picture(
        base64.b64decode(opus.tags["METADATA_BLOCK_PICTURE"][0])
    )
    assert opus_picture.mime == "image/jpeg"
    assert m4a.tags["covr"][0].imageformat == MP4Cover.FORMAT_JPEG


@pytest.mark.parametrize("format_id", ["774", "141"])
def test_real_sample_alias_planning_preserves_embedded_content(
    format_id: str,
) -> None:
    path = _sample_path(format_id)
    expected_hash = SAMPLES[format_id]["sha256"]
    original_metadata = MutagenMetadataReader().read(path)
    original_cover = _cover_bytes(path, format_id)
    normalizer = ArtistAliasNormalizer(
        (ArtistAliasRule("Frédéric Chopin", "Fryderyk Chopin"),)
    )

    item = RenamePlanner(
        template="【{artist}】 {title}",
        normalizer=normalizer,
    ).plan([path]).items[0]

    assert item.status is RenameStatus.READY
    assert item.destination_path == path.with_name(
        f"【Fryderyk Chopin】 {TITLE}{path.suffix}"
    )
    assert item.metadata == original_metadata == _expected_metadata(format_id)
    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == "Fryderyk Chopin"
    assert item.transformations[0].before == "Frédéric Chopin"
    assert _sha256(path) == expected_hash
    assert MutagenMetadataReader().read(path) == original_metadata
    assert _cover_bytes(path, format_id) == original_cover


@pytest.mark.parametrize("format_id", ["774", "141"])
def test_real_sample_copy_can_be_renamed_and_undone_without_content_change(
    format_id: str, tmp_path: Path
) -> None:
    original = _sample_path(format_id)
    copied = tmp_path / f"source{SAMPLES[format_id]['suffix']}"
    shutil.copy2(original, copied)
    original_hash = _sha256(original)
    original_cover = _cover_bytes(original, format_id)
    expected_metadata = _expected_metadata(format_id)

    plan = RenamePlanner().plan([copied])
    destination = plan.items[0].destination_path
    assert destination is not None
    result = RenameExecutor().execute(plan)

    assert result.outcome is TransactionOutcome.SUCCEEDED
    assert not copied.exists()
    assert destination.exists()
    assert _sha256(destination) == original_hash == SAMPLES[format_id]["sha256"]
    assert _sha256(original) == original_hash
    assert MutagenMetadataReader().read(destination) == expected_metadata
    assert _cover_bytes(destination, format_id) == original_cover
    if format_id == "774":
        renamed = OggOpus(destination)
        picture = Picture(
            base64.b64decode(renamed.tags["METADATA_BLOCK_PICTURE"][0])
        )
        assert picture.mime == "image/jpeg"
    else:
        renamed = MP4(destination)
        assert renamed.tags["covr"][0].imageformat == MP4Cover.FORMAT_JPEG

    undo = UndoExecutor().undo(result)

    assert undo.outcome is UndoOutcome.SUCCEEDED
    assert copied.exists()
    assert not destination.exists()
    assert _sha256(copied) == original_hash
    assert _sha256(original) == original_hash
    assert MutagenMetadataReader().read(copied) == expected_metadata
    assert _cover_bytes(copied, format_id) == original_cover
    assert not list(tmp_path.glob(".music-renamer-*.tmp"))

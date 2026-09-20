from music_renamer_core import (
    TrackMetadata,
    normalize_m4a_tags,
    normalize_opus_tags,
)


def test_opus_metadata_normalization() -> None:
    tags = {
        "TITLE": ["Song"],
        "artist": ["Artist"],
        "ALBUM": ["Album"],
        "TRACKNUMBER": ["03"],
        "DATE": ["2026-01-02"],
        "YOUTUBE_ID": ["abc123"],
        "SOURCE_URL": ["https://youtu.be/abc123"],
        "PLAYLIST_TITLE": ["Playlist"],
        "PLAYLIST_INDEX": ["7"],
        "PLAYLIST_ID": ["PL123"],
        "SOURCE_FORMAT_ID": ["251"],
        "SOURCE_CODEC": ["opus"],
        "SOURCE_ABR": ["160"],
        "SOURCE_CLIENT": ["web"],
        "SOURCE_QUALITY": ["Standard Opus"],
        "DOWNLOAD_DATE": ["2026-09-19"],
    }

    assert normalize_opus_tags(tags) == TrackMetadata(
        title="Song",
        artist="Artist",
        album="Album",
        track_number="03",
        date="2026-01-02",
        youtube_id="abc123",
        source_url="https://youtu.be/abc123",
        playlist_title="Playlist",
        playlist_index="7",
        playlist_id="PL123",
        source_format_id="251",
        source_codec="opus",
        source_abr="160",
        source_client="web",
        source_quality="Standard Opus",
        download_date="2026-09-19",
    )


def test_m4a_metadata_normalization() -> None:
    tags = {
        "©nam": ["Song"],
        "©ART": ["Artist"],
        "©alb": ["Album"],
        "trkn": [(3, 12)],
        "©day": ["2026"],
        "----:com.apple.iTunes:YOUTUBE_ID": [b"abc123"],
        "----:com.apple.iTunes:SOURCE_URL": [b"https://youtu.be/abc123"],
        "----:com.apple.iTunes:PLAYLIST_TITLE": [b"Playlist"],
        "----:com.apple.iTunes:PLAYLIST_INDEX": [b"7"],
        "----:com.apple.iTunes:PLAYLIST_ID": [b"PL123"],
        "----:com.apple.iTunes:SOURCE_FORMAT_ID": [b"141"],
        "----:com.apple.iTunes:SOURCE_CODEC": [b"aac"],
        "----:com.apple.iTunes:SOURCE_ABR": [b"256"],
        "----:com.apple.iTunes:SOURCE_CLIENT": [b"ios"],
        "----:com.apple.iTunes:SOURCE_QUALITY": [b"Premium AAC"],
        "----:com.apple.iTunes:DOWNLOAD_DATE": [b"2026-09-19"],
    }

    result = normalize_m4a_tags(tags)

    assert result.track_number == "3"
    assert result.youtube_id == "abc123"
    assert result.source_codec == "aac"
    assert result.playlist_title == "Playlist"
    assert result.download_date == "2026-09-19"


def test_missing_optional_metadata_is_valid() -> None:
    assert normalize_opus_tags({"TITLE": ["Song"]}) == TrackMetadata(title="Song")


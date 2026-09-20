from music_renamer_core import TrackMetadata
from music_renamer_core.inspect_metadata import format_metadata


def test_inspector_uses_complete_normalized_schema_and_shows_none() -> None:
    output = format_metadata(
        TrackMetadata(
            title="Song",
            artist="Artist",
            source_format_id="774",
            download_date="2026-09-19",
        )
    )

    assert output.splitlines() == [
        "title = Song",
        "artist = Artist",
        "album = None",
        "track_number = None",
        "date = None",
        "",
        "youtube_id = None",
        "source_url = None",
        "",
        "playlist_title = None",
        "playlist_index = None",
        "playlist_id = None",
        "",
        "source_format_id = 774",
        "source_codec = None",
        "source_abr = None",
        "source_client = None",
        "source_quality = None",
        "",
        "download_date = 2026-09-19",
    ]

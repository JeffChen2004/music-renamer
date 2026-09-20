import pytest

from music_renamer_core import (
    FilenameTemplate,
    MissingTemplateValueError,
    TrackMetadata,
)


def test_template_rendering() -> None:
    template = FilenameTemplate("{artist} - {title}")
    metadata = TrackMetadata(title="アイドル", artist="YOASOBI")

    assert template.render(metadata) == "YOASOBI - アイドル"


@pytest.mark.parametrize(
    ("metadata", "missing"),
    [
        (TrackMetadata(title="Song"), ("artist",)),
        (TrackMetadata(artist="Artist"), ("title",)),
        (TrackMetadata(), ("artist", "title")),
    ],
)
def test_missing_artist_or_title(metadata: TrackMetadata, missing: tuple[str, ...]) -> None:
    with pytest.raises(MissingTemplateValueError) as exc_info:
        FilenameTemplate().render(metadata)

    assert exc_info.value.missing_fields == missing


def test_future_placeholders_are_already_supported() -> None:
    metadata = TrackMetadata(album="Album", track_number="02", title="Song")
    assert FilenameTemplate("{track_number} - {album} - {title}").render(metadata) == (
        "02 - Album - Song"
    )


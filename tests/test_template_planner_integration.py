from pathlib import Path

import pytest

from music_renamer_core import RenamePlanner, RenameStatus, TrackMetadata


class FakeReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def _plan_one(
    tmp_path: Path,
    *,
    template: str,
    metadata: TrackMetadata,
    suffix: str = ".opus",
):
    source = tmp_path / f"source{suffix}"
    source.write_bytes(b"audio placeholder")
    reader = FakeReader({source.name: metadata})
    plan = RenamePlanner(template, reader=reader).plan([source])
    return source, plan, plan.items[0]


@pytest.mark.parametrize(
    ("artist", "title", "expected_name"),
    [
        ("TOGENASHI TOGEARI", "arrow", "【TOGENASHI TOGEARI】 arrow.opus"),
        (
            "GIRLS BAND CRY Channel",
            "【Official Music Video】トゲナシトゲアリ「偽りの理」 - "
            "アニメ「ガールズバンドクライ」",
            "【GIRLS BAND CRY Channel】 【Official Music Video】"
            "トゲナシトゲアリ「偽りの理」 - アニメ「ガールズバンドクライ」.opus",
        ),
    ],
)
def test_real_world_unicode_format_preserves_raw_metadata(
    tmp_path: Path, artist: str, title: str, expected_name: str
) -> None:
    source, plan, item = _plan_one(
        tmp_path,
        template="【{artist}】 {title}",
        metadata=TrackMetadata(artist=artist, title=title),
    )

    assert plan.is_safe
    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / expected_name
    assert item.metadata == TrackMetadata(artist=artist, title=title)
    assert source.exists()
    assert not item.destination_path.exists()


@pytest.mark.parametrize(
    ("template", "expected_stem"),
    [
        ("{artist} - {title}", "TOGENASHI TOGEARI - arrow"),
        ("【{artist}】 {title}", "【TOGENASHI TOGEARI】 arrow"),
        ("{track_number}. 【{artist}】 {title}", "07. 【TOGENASHI TOGEARI】 arrow"),
        (
            "【{artist}】 {title} [{album}]",
            "【TOGENASHI TOGEARI】 arrow [Togeari]",
        ),
    ],
)
def test_common_formats_plan_with_complete_metadata(
    tmp_path: Path, template: str, expected_stem: str
) -> None:
    _, plan, item = _plan_one(
        tmp_path,
        template=template,
        metadata=TrackMetadata(
            artist="TOGENASHI TOGEARI",
            title="arrow",
            album="Togeari",
            track_number="07",
        ),
    )

    assert plan.is_safe
    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / f"{expected_stem}.opus"


def test_missing_album_is_an_item_error_and_blocks_the_batch(tmp_path: Path) -> None:
    complete = tmp_path / "complete.opus"
    missing = tmp_path / "missing.opus"
    complete.write_bytes(b"complete")
    missing.write_bytes(b"missing")
    reader = FakeReader(
        {
            complete.name: TrackMetadata(
                artist="Artist", title="Complete", album="Album"
            ),
            missing.name: TrackMetadata(artist="Artist", title="Missing"),
        }
    )

    plan = RenamePlanner(
        "【{artist}】 {title} [{album}]", reader=reader
    ).plan([complete, missing])
    complete_item, missing_item = plan.items

    assert complete_item.status is RenameStatus.READY
    assert complete_item.destination_path == tmp_path / "【Artist】 Complete [Album].opus"
    assert missing_item.status is RenameStatus.ERROR
    assert missing_item.destination_path is None
    assert missing_item.errors == ("Missing metadata: album",)
    assert missing_item.issues[0].code == "filename_generation_failed"
    assert not plan.is_safe


@pytest.mark.parametrize("suffix", [".opus", ".m4a", ".OPUS"])
def test_template_preserves_source_extension_exactly(
    tmp_path: Path, suffix: str
) -> None:
    _, _, item = _plan_one(
        tmp_path,
        template="【{artist}】 {title}",
        metadata=TrackMetadata(artist="Artist", title="Song"),
        suffix=suffix,
    )

    assert item.destination_path == tmp_path / f"【Artist】 Song{suffix}"


def test_sanitization_runs_after_unicode_template_rendering(tmp_path: Path) -> None:
    _, plan, item = _plan_one(
        tmp_path,
        template="【{artist}】 {title}",
        metadata=TrackMetadata(artist="TOGENASHI TOGEARI", title="arrow?"),
    )

    assert plan.is_safe
    assert item.status is RenameStatus.WARNING
    assert item.destination_path == tmp_path / "【TOGENASHI TOGEARI】 arrow_.opus"
    assert item.warnings == ("Filename was adjusted for Windows compatibility",)

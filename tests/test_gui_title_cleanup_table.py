from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    MetadataNormalizationPipeline,
    RenamePlan,
    RenamePlanner,
    RenameStatus,
    TitleCleanupNormalizer,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TrackMetadata,
)
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.table_model import PreviewTableModel


OFFICIAL_PREFIX = "【Official Music Video】"
ANIME_SUFFIX = " - アニメ「ガールズバンドクライ」"


class MappingReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def prefix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


def test_table_displays_effective_title_and_field_specific_ordered_trace(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw_title = (
        f"{OFFICIAL_PREFIX}トゲナシトゲアリ「偽りの理」{ANIME_SUFFIX}"
    )
    raw = TrackMetadata(
        artist="GIRLS BAND CRY Channel",
        title=raw_title,
    )
    pipeline = MetadataNormalizationPipeline(
        (
            ArtistAliasNormalizer(
                (
                    ArtistAliasRule(
                        "GIRLS BAND CRY Channel",
                        "TOGENASHI TOGEARI",
                    ),
                )
            ),
            TitleCleanupNormalizer(
                (prefix(OFFICIAL_PREFIX), suffix(ANIME_SUFFIX))
            ),
        )
    )
    plan = RenamePlanner(
        "【{artist}】 {title}",
        reader=MappingReader({source.name: raw}),
        normalizer=pipeline,
    ).plan([source])
    model = PreviewTableModel()
    model.set_plan(plan)
    item = model.item_at(0)

    assert item.metadata is raw
    assert item.metadata.title == raw_title
    assert model.index(0, 2).data() == "TOGENASHI TOGEARI"
    assert model.index(0, 3).data() == "トゲナシトゲアリ「偽りの理」"
    assert item.destination_path is not None
    assert model.index(0, 1).data() == item.destination_path.name
    assert model.index(0, 1).data() == (
        "【TOGENASHI TOGEARI】 トゲナシトゲアリ「偽りの理」.opus"
    )

    artist_tooltip = model.index(0, 2).data(Qt.ItemDataRole.ToolTipRole)
    assert "原始藝人：GIRLS BAND CRY Channel" in artist_tooltip
    assert "套用後藝人：TOGENASHI TOGEARI" in artist_tooltip
    assert "標題" not in artist_tooltip

    title_tooltip = model.index(0, 3).data(Qt.ItemDataRole.ToolTipRole)
    assert f"原始標題：{raw_title}" in title_tooltip
    assert "套用後標題：トゲナシトゲアリ「偽りの理」" in title_tooltip
    assert f"1. 移除開頭文字：{OFFICIAL_PREFIX}" in title_tooltip
    assert f"2. 移除結尾文字：{ANIME_SUFFIX}" in title_tooltip
    assert title_tooltip.index("1. 移除開頭文字") < title_tooltip.index(
        "2. 移除結尾文字"
    )
    assert "藝人別名" not in title_tooltip
    assert model.index(0, 4).data() == "就緒"
    assert model.index(0, 5).data() == ""


def test_title_without_cleanup_transformation_has_no_extra_tooltip(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.m4a"
    source.write_bytes(b"source")
    raw = TrackMetadata(artist="Artist", title="Song")
    item = RenamePlanner(
        reader=MappingReader({source.name: raw})
    ).plan([source]).items[0]
    model = PreviewTableModel()
    model.set_plan(RenamePlan((item,)))

    assert model.index(0, 3).data() == "Song"
    assert model.index(0, 3).data(Qt.ItemDataRole.ToolTipRole) is None


def test_normalized_empty_title_uses_structured_reason_and_disables_rename(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    rule = prefix(OFFICIAL_PREFIX)
    plan = RenamePlanner(
        reader=MappingReader(
            {
                source.name: TrackMetadata(
                    artist="Artist",
                    title=OFFICIAL_PREFIX,
                )
            }
        ),
        normalizer=TitleCleanupNormalizer((rule,)),
    ).plan([source])
    controller = ApplicationController(title_cleanup_rules=(rule,))
    controller.select_folder(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    model = PreviewTableModel()
    model.set_plan(plan)

    assert plan.items[0].status is RenameStatus.ERROR
    assert plan.items[0].issues[0].code == "normalized_title_empty"
    assert model.index(0, 5).data() == "標題清理後不可為空白"
    assert not controller.derive_ui_state().rename_enabled


def test_cleanup_collision_keeps_core_duplicate_destination_presentation(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.opus"
    second = tmp_path / "second.opus"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    rules = (suffix(" [Official MV]"), suffix(" [Lyrics]"))
    plan = RenamePlanner(
        reader=MappingReader(
            {
                first.name: TrackMetadata(
                    artist="Artist", title="Song [Official MV]"
                ),
                second.name: TrackMetadata(
                    artist="Artist", title="Song [Lyrics]"
                ),
            }
        ),
        normalizer=TitleCleanupNormalizer(rules),
    ).plan([first, second])
    model = PreviewTableModel()
    model.set_plan(plan)

    assert not plan.is_safe
    assert all(item.status is RenameStatus.ERROR for item in plan.items)
    assert all(
        "重複的目標檔名" in model.index(row, 5).data()
        for row in range(2)
    )

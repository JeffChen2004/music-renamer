from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    RenamePlanner,
    RenameStatus,
    TrackMetadata,
)
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.settings import ArtistAliasSettingsStore
from music_renamer_gui.table_model import PreviewTableModel


class MappingReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def _plan(
    paths: list[Path],
    metadata_by_name: dict[str, TrackMetadata],
    rules: tuple[ArtistAliasRule, ...],
):
    return RenamePlanner(
        "【{artist}】 {title}",
        reader=MappingReader(metadata_by_name),
        normalizer=ArtistAliasNormalizer(rules),
    ).plan(paths)


def test_real_world_alias_keeps_raw_title_and_displays_trace(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw_title = (
        "【Official Music Video】トゲナシトゲアリ「偽りの理」 - "
        "アニメ「ガールズバンドクライ」"
    )
    raw = TrackMetadata(
        artist="GIRLS BAND CRY Channel",
        title=raw_title,
    )
    rules = (
        ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),
    )
    plan = _plan([source], {source.name: raw}, rules)
    controller = ApplicationController(artist_alias_rules=rules)
    controller.select_folder(tmp_path)
    controller.set_template_text("【{artist}】 {title}")
    controller.accept_plan(plan, revision=controller.input_revision)
    model = PreviewTableModel()
    model.set_plan(controller.active_plan)
    item = model.item_at(0)

    assert item.status is RenameStatus.READY
    assert item.metadata is raw
    assert item.metadata.artist == "GIRLS BAND CRY Channel"
    assert item.metadata.title == raw_title
    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == "TOGENASHI TOGEARI"
    assert item.effective_metadata.title == raw_title
    assert item.destination_path == tmp_path / (
        f"【TOGENASHI TOGEARI】 {raw_title}.opus"
    )
    assert model.index(0, 1).data() == item.destination_path.name
    assert model.index(0, 2).data() == "TOGENASHI TOGEARI"
    tooltip = model.index(0, 2).data(Qt.ItemDataRole.ToolTipRole)
    assert "原始藝人：GIRLS BAND CRY Channel" in tooltip
    assert "套用後藝人：TOGENASHI TOGEARI" in tooltip
    assert "規則：藝人別名" in tooltip
    assert model.index(0, 4).data() == "就緒"
    assert model.index(0, 5).data() == ""
    assert controller.derive_ui_state().rename_enabled


def test_topic_suffix_requires_an_explicit_rule(tmp_path: Path) -> None:
    without_rule = tmp_path / "without.opus"
    with_rule = tmp_path / "with.opus"
    without_rule.write_bytes(b"without")
    with_rule.write_bytes(b"with")
    metadata = TrackMetadata(
        artist="TOGENASHI TOGEARI - Topic",
        title="Song",
    )

    unchanged = _plan(
        [without_rule],
        {without_rule.name: metadata},
        (),
    ).items[0]
    aliased = _plan(
        [with_rule],
        {with_rule.name: metadata},
        (
            ArtistAliasRule(
                "TOGENASHI TOGEARI - Topic",
                "TOGENASHI TOGEARI",
            ),
        ),
    ).items[0]

    assert unchanged.destination_path == tmp_path / (
        "【TOGENASHI TOGEARI - Topic】 Song.opus"
    )
    assert unchanged.transformations == ()
    assert aliased.destination_path == tmp_path / (
        "【TOGENASHI TOGEARI】 Song.opus"
    )
    assert aliased.transformations[0].kind == "artist_alias"


def test_alias_collision_remains_a_core_error_and_disables_gui_rename(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.opus"
    second = tmp_path / "second.opus"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    rules = (
        ArtistAliasRule("A", "CANONICAL"),
        ArtistAliasRule("B", "CANONICAL"),
    )
    plan = _plan(
        [first, second],
        {
            first.name: TrackMetadata(artist="A", title="Same"),
            second.name: TrackMetadata(artist="B", title="Same"),
        },
        rules,
    )
    controller = ApplicationController(artist_alias_rules=rules)
    controller.select_folder(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    model = PreviewTableModel()
    model.set_plan(plan)

    assert [item.status for item in plan.items] == [
        RenameStatus.ERROR,
        RenameStatus.ERROR,
    ]
    assert all(model.index(row, 4).data() == "錯誤" for row in range(2))
    assert all(
        "重複的目標檔名" in model.index(row, 5).data()
        for row in range(2)
    )
    assert not controller.derive_ui_state().rename_enabled


def test_window_applies_accepted_aliases_and_invalidates_preview(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    saved_rules = (ArtistAliasRule("Raw", "Canonical"),)

    class AcceptedDialog:
        def __init__(self, rules, settings, parent) -> None:
            self.saved_rules = saved_rules

        def exec(self):
            return QDialog.DialogCode.Accepted

    controller = ApplicationController()
    controller.select_folder(tmp_path)
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    plan = _plan(
        [source],
        {"source.opus": TrackMetadata(artist="Raw", title="Song")},
        (),
    )
    controller.accept_plan(plan, revision=controller.input_revision)
    revision = controller.input_revision
    store = ArtistAliasSettingsStore(tmp_path / "settings.json")
    monkeypatch.setattr(
        "music_renamer_gui.main_window.ArtistAliasDialog",
        AcceptedDialog,
    )
    window = MainWindow(controller, alias_settings=store)
    qtbot.addWidget(window)

    qtbot.mouseClick(window.alias_button, Qt.MouseButton.LeftButton)

    assert controller.artist_alias_rules == saved_rules
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert not window.rename_button.isEnabled()


def test_identical_accepted_aliases_preserve_current_preview(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    rules = (ArtistAliasRule("Raw", "Canonical"),)

    class AcceptedDialog:
        def __init__(self, existing, settings, parent) -> None:
            self.saved_rules = rules

        def exec(self):
            return QDialog.DialogCode.Accepted

    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    controller = ApplicationController(artist_alias_rules=rules)
    controller.select_folder(tmp_path)
    plan = _plan(
        [source],
        {source.name: TrackMetadata(artist="Raw", title="Song")},
        rules,
    )
    controller.accept_plan(plan, revision=controller.input_revision)
    revision = controller.input_revision
    monkeypatch.setattr(
        "music_renamer_gui.main_window.ArtistAliasDialog",
        AcceptedDialog,
    )
    window = MainWindow(
        controller,
        alias_settings=ArtistAliasSettingsStore(tmp_path / "settings.json"),
    )
    qtbot.addWidget(window)

    qtbot.mouseClick(window.alias_button, Qt.MouseButton.LeftButton)

    assert controller.input_revision == revision
    assert controller.active_plan is plan
    assert window.preview_model.rowCount() == 1
    assert window.rename_button.isEnabled()


def test_cancelled_alias_dialog_preserves_controller_and_preview(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    class CancelledDialog:
        saved_rules = None

        def __init__(self, rules, settings, parent) -> None:
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _plan(
        [source],
        {source.name: TrackMetadata(artist="Raw", title="Song")},
        (),
    )
    controller.accept_plan(plan, revision=controller.input_revision)
    revision = controller.input_revision
    monkeypatch.setattr(
        "music_renamer_gui.main_window.ArtistAliasDialog",
        CancelledDialog,
    )
    window = MainWindow(
        controller,
        alias_settings=ArtistAliasSettingsStore(tmp_path / "settings.json"),
    )
    qtbot.addWidget(window)

    qtbot.mouseClick(window.alias_button, Qt.MouseButton.LeftButton)

    assert controller.artist_alias_rules == ()
    assert controller.input_revision == revision
    assert controller.active_plan is plan

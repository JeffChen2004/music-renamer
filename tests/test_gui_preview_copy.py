from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication

from music_renamer_core import (
    MetadataResolution,
    MetadataTransformation,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TrackMetadata,
)
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.preview_table import PreviewTableView
from music_renamer_gui.table_model import PreviewTableModel


def _plan(tmp_path: Path) -> RenamePlan:
    raw = TrackMetadata(
        artist="GIRLS BAND CRY Channel",
        title="【Official Music Video】トゲナシトゲアリ「偽りの理」",
    )
    effective = TrackMetadata(
        artist="TOGENASHI TOGEARI",
        title="トゲナシトゲアリ「偽りの理」",
    )
    first = RenamePlanItem(
        source_path=tmp_path / "source.opus",
        destination_path=(
            tmp_path / "【TOGENASHI TOGEARI】 トゲナシトゲアリ「偽りの理」.opus"
        ),
        metadata=raw,
        status=RenameStatus.READY,
        resolution=MetadataResolution(
            raw,
            effective,
            (
                MetadataTransformation(
                    "artist",
                    raw.artist,
                    effective.artist,
                    "artist_alias",
                ),
                MetadataTransformation(
                    "title",
                    raw.title,
                    effective.title,
                    "title_remove_prefix",
                ),
            ),
        ),
    )
    second = RenamePlanItem(
        source_path=tmp_path / "二曲目.m4a",
        destination_path=tmp_path / "【Artist】 日本語タイトル.m4a",
        metadata=TrackMetadata(artist="Artist", title="日本語タイトル"),
        status=RenameStatus.READY,
    )
    return RenamePlan((first, second))


def _view(qtbot, tmp_path: Path) -> PreviewTableView:
    model = PreviewTableModel()
    model.set_plan(_plan(tmp_path))
    view = PreviewTableView()
    view.setModel(model)
    qtbot.addWidget(view)
    return view


def _select(view: PreviewTableView, *cells: tuple[int, int]) -> None:
    selection = view.selectionModel()
    selection.clearSelection()
    for row, column in cells:
        selection.select(
            view.model().index(row, column),
            QItemSelectionModel.SelectionFlag.Select,
        )


def test_single_cell_copy_uses_display_text(qtbot, tmp_path: Path) -> None:
    view = _view(qtbot, tmp_path)
    _select(view, (0, 1))

    view.copy_selection()

    assert QApplication.clipboard().text() == (
        "【TOGENASHI TOGEARI】 トゲナシトゲアリ「偽りの理」.opus"
    )


def test_same_row_copy_preserves_effective_unicode_and_empty_reason(
    qtbot,
    tmp_path: Path,
) -> None:
    view = _view(qtbot, tmp_path)
    _select(view, (0, 1), (0, 2), (0, 3), (0, 5))

    view.copy_selection()

    assert QApplication.clipboard().text() == (
        "【TOGENASHI TOGEARI】 トゲナシトゲアリ「偽りの理」.opus\t"
        "TOGENASHI TOGEARI\tトゲナシトゲアリ「偽りの理」\t"
    )


def test_sparse_multiple_rows_use_compact_visual_order(qtbot, tmp_path: Path) -> None:
    view = _view(qtbot, tmp_path)
    view.horizontalHeader().moveSection(3, 0)
    _select(view, (1, 3), (0, 2), (1, 0))

    assert view.selected_display_text() == (
        "TOGENASHI TOGEARI\n日本語タイトル\t二曲目.m4a"
    )


def test_no_selection_keeps_existing_clipboard_text(qtbot, tmp_path: Path) -> None:
    view = _view(qtbot, tmp_path)
    QApplication.clipboard().setText("existing")
    view.clearSelection()

    view.copy_selection()

    assert QApplication.clipboard().text() == "existing"


def test_single_empty_reason_cell_copies_empty_text(qtbot, tmp_path: Path) -> None:
    view = _view(qtbot, tmp_path)
    QApplication.clipboard().setText("existing")
    _select(view, (0, 5))

    view.copy_selection()

    assert QApplication.clipboard().text() == ""


def test_standard_copy_shortcut_and_context_action_share_copy_path(
    qtbot,
    tmp_path: Path,
) -> None:
    view = _view(qtbot, tmp_path)
    view.show()
    qtbot.waitExposed(view)
    view.activateWindow()
    view.setFocus()
    qtbot.waitUntil(view.isActiveWindow)
    _select(view, (0, 0), (0, 1))
    expected = (
        "source.opus\t"
        "【TOGENASHI TOGEARI】 トゲナシトゲアリ「偽りの理」.opus"
    )

    QApplication.clipboard().clear()
    qtbot.keyClick(
        view.viewport(),
        Qt.Key.Key_C,
        Qt.KeyboardModifier.ControlModifier,
    )
    assert QApplication.clipboard().text() == expected
    assert view.copy_action.shortcut() == QKeySequence(QKeySequence.StandardKey.Copy)
    assert view.copy_action in view.actions()
    assert view.contextMenuPolicy() is Qt.ContextMenuPolicy.ActionsContextMenu

    QApplication.clipboard().clear()
    view.copy_action.trigger()
    assert QApplication.clipboard().text() == expected


def test_copy_does_not_change_selection_or_controller_state(
    qtbot,
    tmp_path: Path,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    _select(window.preview_table, (0, 1), (0, 2), (0, 3))
    selected_before = tuple(
        (index.row(), index.column())
        for index in window.preview_table.selectedIndexes()
    )
    state_before = (
        controller.input_revision,
        controller.active_plan,
        controller.plan_revision,
        controller.busy_task,
        controller.latest_execution,
        controller.latest_undo,
        controller.batch_message,
    )

    window.preview_table.copy_selection()

    selected_after = tuple(
        (index.row(), index.column())
        for index in window.preview_table.selectedIndexes()
    )
    state_after = (
        controller.input_revision,
        controller.active_plan,
        controller.plan_revision,
        controller.busy_task,
        controller.latest_execution,
        controller.latest_undo,
        controller.batch_message,
    )
    assert selected_after == selected_before
    assert state_after == state_before

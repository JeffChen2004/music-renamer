"""Clipboard support for the read-only preview table."""

from __future__ import annotations

from itertools import groupby

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QAbstractItemView, QApplication, QTableView


class PreviewTableView(QTableView):
    """Copy selected display cells without consulting application state."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

        self.copy_action = QAction("複製", self)
        self.copy_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Copy))
        self.copy_action.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.copy_action.triggered.connect(self.copy_selection)
        self.addAction(self.copy_action)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)

    def selected_display_text(self) -> str:
        """Format selected display values in deterministic visual order.

        Sparse selections remain compact: only selected cells are emitted,
        grouped by row and separated by tabs within each row.
        """

        indexes = tuple(index for index in self.selectedIndexes() if index.isValid())
        ordered = sorted(indexes, key=self._visual_position)
        lines: list[str] = []
        for _, row_indexes in groupby(
            ordered,
            key=lambda index: self.verticalHeader().visualIndex(index.row()),
        ):
            values = (self._display_text(index) for index in row_indexes)
            lines.append("\t".join(values))
        return "\n".join(lines)

    def copy_selection(self) -> None:
        """Copy selected display values; do nothing when no cells are selected."""

        if not self.selectedIndexes():
            return
        QApplication.clipboard().setText(self.selected_display_text())

    def _visual_position(self, index: QModelIndex) -> tuple[int, int]:
        return (
            self.verticalHeader().visualIndex(index.row()),
            self.horizontalHeader().visualIndex(index.column()),
        )

    @staticmethod
    def _display_text(index: QModelIndex) -> str:
        value = index.data(Qt.ItemDataRole.DisplayRole)
        return "" if value is None else str(value)

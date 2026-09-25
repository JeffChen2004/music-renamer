"""Read-only Qt projection of immutable Core rename-plan items."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from music_renamer_core import RenamePlan, RenamePlanItem, RenameStatus


class PreviewTableModel(QAbstractTableModel):
    HEADERS = ("Original filename", "New filename", "Artist", "Title", "Status", "Reason")
    STATUS_TEXT = {
        RenameStatus.READY: "Ready",
        RenameStatus.WARNING: "Warning",
        RenameStatus.ERROR: "Error",
        RenameStatus.UNCHANGED: "Unchanged",
    }

    def __init__(self) -> None:
        super().__init__()
        self._plan: RenamePlan | None = None
        self._items: tuple[RenamePlanItem, ...] = ()

    def set_plan(self, plan: RenamePlan | None) -> None:
        if plan is self._plan:
            return
        self.beginResetModel()
        self._plan = plan
        self._items = () if plan is None else plan.items
        self.endResetModel()

    def item_at(self, row: int) -> RenamePlanItem:
        return self._items[row]

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            if 0 <= section < len(self.HEADERS):
                return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        if not 0 <= index.column() < len(self.HEADERS):
            return None
        item = self._items[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.UserRole:
            return item
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == 0:
                return str(item.source_path)
            if column == 1 and item.destination_path is not None:
                return str(item.destination_path)
            if column == 5:
                return self._reason(item, detailed=True)
            return None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if column == 0:
            return item.source_path.name
        if column == 1:
            return item.destination_path.name if item.destination_path else "—"
        if column == 2:
            return item.metadata.artist if item.metadata and item.metadata.artist else "—"
        if column == 3:
            return item.metadata.title if item.metadata and item.metadata.title else "—"
        if column == 4:
            return self.STATUS_TEXT[item.status]
        return self._reason(item, detailed=False)

    @staticmethod
    def _reason(item: RenamePlanItem, *, detailed: bool) -> str:
        messages = list(dict.fromkeys((*item.errors, *item.warnings, *(issue.message for issue in item.issues))))
        if not detailed:
            return "; ".join(messages)
        details = [*messages]
        details.extend(
            f"{issue.code}: {issue.message}"
            + (f" ({issue.path})" if issue.path is not None else "")
            for issue in item.issues
        )
        return "\n".join(details)

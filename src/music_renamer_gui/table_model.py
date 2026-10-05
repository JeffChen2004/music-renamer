"""Read-only Qt projection of immutable Core rename-plan items."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from music_renamer_core import RenamePlan, RenamePlanItem, RenameStatus

from .controller import validation_issue_text, warning_text
from .format_editor import FIELD_LABELS


_TITLE_TRANSFORMATION_LABELS = {
    "title_remove_prefix": "移除開頭文字",
    "title_remove_suffix": "移除結尾文字",
    "title_extraction": "標題擷取",
}
_EXTRACTION_KIND_LABELS = {
    "artist_quoted_title": "Artist「Title」",
    "title_slash_artist": "Title ⧸ Artist",
}


class PreviewTableModel(QAbstractTableModel):
    HEADERS = ("原始檔名", "新檔名", "藝人", "標題", "狀態", "原因")
    STATUS_TEXT = {
        RenameStatus.READY: "就緒",
        RenameStatus.WARNING: "警告",
        RenameStatus.ERROR: "錯誤",
        RenameStatus.UNCHANGED: "不變",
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
            if column == 2:
                transformation = next(
                    (
                        entry
                        for entry in item.transformations
                        if entry.field == "artist"
                        and entry.kind == "artist_alias"
                    ),
                    None,
                )
                if transformation is not None:
                    return (
                        f"原始藝人：{transformation.before or '—'}\n"
                        f"套用後藝人：{transformation.after or '—'}\n"
                        "規則：藝人別名"
                    )
            if column == 3:
                return self._title_tooltip(item)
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
            metadata = item.effective_metadata
            return metadata.artist if metadata and metadata.artist else "—"
        if column == 3:
            metadata = item.effective_metadata
            return metadata.title if metadata and metadata.title else "—"
        if column == 4:
            return self.STATUS_TEXT[item.status]
        return self._reason(item, detailed=False)

    @staticmethod
    def _title_tooltip(item: RenamePlanItem) -> str | None:
        traces = item.context_resolution.traces if item.context_resolution else ()
        if traces or any(
            entry.field == "title" and entry.kind == "title_extraction"
            for entry in item.transformations
        ):
            raw = item.metadata
            final = item.effective_metadata
            lines = [f"原始標題：{raw.title if raw and raw.title else '—'}"]
            for transformation in item.transformations:
                if transformation.field != "title":
                    continue
                label = _TITLE_TRANSFORMATION_LABELS.get(
                    transformation.kind, transformation.kind
                )
                lines.extend((
                    "", f"{label}：", transformation.before or "—",
                    "→ " + (transformation.after or "—"),
                ))
                if transformation.rule_key is not None:
                    lines.append(f"規則：{transformation.rule_key}")
            lines.extend(("", f"最終標題：{final.title if final and final.title else '—'}"))
            if traces:
                lines.extend(("", "擷取欄位："))
                for trace in traces:
                    label = FIELD_LABELS.get(trace.field_name, trace.field_name)
                    kind = _EXTRACTION_KIND_LABELS.get(
                        trace.extraction_kind, trace.extraction_kind
                    )
                    lines.extend((
                        "", f"{label} ({trace.field_name})",
                        f"值：{trace.value}", f"規則：{trace.rule_id}",
                        f"類型：{kind}", f"來源：{trace.source_field}",
                        f"來源值：{trace.source_value}",
                    ))
            return "\n".join(lines)

        transformations = tuple(
            entry
            for entry in item.transformations
            if entry.field == "title"
            and entry.kind in ("title_remove_prefix", "title_remove_suffix")
        )
        if not transformations:
            return None

        raw_metadata = (
            item.resolution.raw_metadata
            if item.resolution is not None
            else item.metadata
        )
        effective_metadata = item.effective_metadata
        lines = [
            f"原始標題：{raw_metadata.title if raw_metadata and raw_metadata.title else '—'}",
            "套用後標題："
            + (
                effective_metadata.title
                if effective_metadata and effective_metadata.title
                else "—"
            ),
            "已套用的標題清理：",
        ]
        for index, transformation in enumerate(transformations, start=1):
            rule_text = (
                transformation.rule_key.split(":", 1)[1]
                if transformation.rule_key
                and ":" in transformation.rule_key
                else "—"
            )
            lines.append(
                f"{index}. {_TITLE_TRANSFORMATION_LABELS[transformation.kind]}：{rule_text}"
            )
        return "\n".join(lines)

    @staticmethod
    def _reason(item: RenamePlanItem, *, detailed: bool) -> str:
        issue_messages = {
            issue.message: validation_issue_text(issue) for issue in item.issues
        }
        messages = list(
            dict.fromkeys(
                (
                    *(issue_messages.get(message, message) for message in item.errors),
                    *(warning_text(message) for message in item.warnings),
                    *(validation_issue_text(issue) for issue in item.issues),
                )
            )
        )
        if not detailed:
            return "; ".join(messages)
        details = [*messages]
        details.extend(
            f"{issue.code}: {validation_issue_text(issue)}"
            + (f" ({issue.path})" if issue.path is not None else "")
            for issue in item.issues
        )
        return "\n".join(details)

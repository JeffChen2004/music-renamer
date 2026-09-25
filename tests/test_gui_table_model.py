from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt

from music_renamer_core import (
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TrackMetadata,
    ValidationIssue,
)
from music_renamer_gui.table_model import PreviewTableModel


def test_table_columns_rows_values_and_immutable_mapping(tmp_path: Path) -> None:
    source = tmp_path / "original.opus"
    destination = tmp_path / "Frédéric Chopin - Nocturne.opus"
    item = RenamePlanItem(
        source_path=source,
        destination_path=destination,
        metadata=TrackMetadata(artist="Frédéric Chopin", title="Nocturne"),
        status=RenameStatus.READY,
    )
    model = PreviewTableModel()
    model.set_plan(RenamePlan((item,)))

    assert model.rowCount() == 1
    assert model.columnCount() == 6
    assert [model.headerData(i, Qt.Orientation.Horizontal) for i in range(6)] == list(model.HEADERS)
    assert [model.index(0, i).data() for i in range(6)] == [
        "original.opus", destination.name, "Frédéric Chopin", "Nocturne", "Ready", ""
    ]
    assert model.index(0, 0).data(Qt.ItemDataRole.ToolTipRole) == str(source)
    assert model.index(0, 1).data(Qt.ItemDataRole.ToolTipRole) == str(destination)
    assert model.index(0, 0).data(Qt.ItemDataRole.UserRole) is item
    assert model.item_at(0) is item


def test_missing_metadata_destination_and_structured_reason(tmp_path: Path) -> None:
    source = tmp_path / "bad.m4a"
    issue = ValidationIssue("metadata_read_failed", "Unreadable tags", source)
    item = RenamePlanItem(
        source_path=source,
        destination_path=None,
        metadata=None,
        status=RenameStatus.ERROR,
        errors=("Unreadable tags",),
        issues=(issue,),
    )
    model = PreviewTableModel()
    model.set_plan(RenamePlan((item,)))

    assert [model.index(0, i).data() for i in range(6)] == [
        "bad.m4a", "—", "—", "—", "Error", "Unreadable tags"
    ]
    tooltip = model.index(0, 5).data(Qt.ItemDataRole.ToolTipRole)
    assert "metadata_read_failed" in tooltip
    assert str(source) in tooltip


def test_warning_reason_and_plan_reset(tmp_path: Path) -> None:
    warning = RenamePlanItem(
        source_path=tmp_path / "a.opus",
        destination_path=tmp_path / "b.opus",
        metadata=TrackMetadata(title="A"),
        status=RenameStatus.WARNING,
        warnings=("Filename adjusted",),
    )
    unchanged = RenamePlanItem(
        source_path=tmp_path / "same.m4a",
        destination_path=tmp_path / "same.m4a",
        metadata=None,
        status=RenameStatus.UNCHANGED,
    )
    model = PreviewTableModel()
    model.set_plan(RenamePlan((warning, unchanged)))

    assert model.index(0, 4).data() == "Warning"
    assert model.index(0, 5).data() == "Filename adjusted"
    assert model.index(1, 4).data() == "Unchanged"
    assert model.index(0, 2).data() == "—"
    model.set_plan(None)
    assert model.rowCount() == 0
    model.set_plan(RenamePlan((unchanged,)))
    assert model.rowCount() == 1
    assert model.item_at(0) is unchanged

from PySide6.QtCore import Qt

from music_renamer_core import (
    JapaneseQuotedTitleRule,
    RenamePlanner,
    RuleBasedTemplateContextResolver,
    TrackMetadata,
)
from music_renamer_gui.table_model import PreviewTableModel


def test_existing_table_displays_final_planner_metadata_without_gui_change(tmp_path):
    raw = TrackMetadata(title="Artist「Song」", artist="Channel")

    class Reader:
        def read(self, path):
            return raw

    path = tmp_path / "source.opus"
    path.write_bytes(b"source")
    plan = RenamePlanner(
        reader=Reader(),
        context_resolver=RuleBasedTemplateContextResolver((JapaneseQuotedTitleRule("quote"),)),
    ).plan([path])
    model = PreviewTableModel()
    model.set_plan(plan)
    assert model.data(model.index(0, 1), Qt.ItemDataRole.DisplayRole) == "Channel - Song.opus"
    assert model.data(model.index(0, 2), Qt.ItemDataRole.DisplayRole) == "Channel"
    assert model.data(model.index(0, 3), Qt.ItemDataRole.DisplayRole) == "Song"
    assert plan.items[0].metadata is raw

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from music_renamer_core import ArtistAliasRule
from music_renamer_gui.alias_editor import (
    AliasRuleFormDialog,
    ArtistAliasDialog,
)
from music_renamer_gui.settings import ArtistAliasSettingsError


class RecordingWriter:
    def __init__(self) -> None:
        self.saved: list[tuple[ArtistAliasRule, ...]] = []

    def save(
        self, rules: tuple[ArtistAliasRule, ...]
    ) -> tuple[ArtistAliasRule, ...]:
        snapshot = tuple(rules)
        self.saved.append(snapshot)
        return snapshot


class FailingWriter:
    def save(
        self, rules: tuple[ArtistAliasRule, ...]
    ) -> tuple[ArtistAliasRule, ...]:
        raise ArtistAliasSettingsError(
            "settings_write_failed",
            "permission denied",
            Path("settings.json"),
        )


def test_dialog_displays_existing_aliases(qtbot) -> None:
    rules = (
        ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),
        ArtistAliasRule("トゲナシトゲアリ", "TOGENASHI TOGEARI"),
    )
    dialog = ArtistAliasDialog(rules, RecordingWriter())
    qtbot.addWidget(dialog)
    dialog.show()

    assert dialog.isVisible()
    assert dialog.table.rowCount() == 2
    assert dialog.table.item(0, 0).text() == "GIRLS BAND CRY Channel"
    assert dialog.table.item(0, 1).text() == "TOGENASHI TOGEARI"
    assert dialog.table.item(1, 0).text() == "トゲナシトゲアリ"


def test_add_edit_and_remove_use_rule_form_results(
    qtbot, monkeypatch
) -> None:
    writer = RecordingWriter()
    dialog = ArtistAliasDialog((), writer)
    qtbot.addWidget(dialog)
    results = iter(
        (
            ArtistAliasRule("Raw", "Canonical"),
            ArtistAliasRule("Raw edited", "Canonical edited"),
        )
    )
    monkeypatch.setattr(
        AliasRuleFormDialog,
        "get_rule",
        staticmethod(lambda *args: next(results)),
    )

    qtbot.mouseClick(dialog.add_button, Qt.MouseButton.LeftButton)
    assert dialog.draft_rules == (ArtistAliasRule("Raw", "Canonical"),)

    dialog.table.selectRow(0)
    qtbot.mouseClick(dialog.edit_button, Qt.MouseButton.LeftButton)
    assert dialog.draft_rules == (
        ArtistAliasRule("Raw edited", "Canonical edited"),
    )

    dialog.table.selectRow(0)
    qtbot.mouseClick(dialog.remove_button, Qt.MouseButton.LeftButton)
    assert dialog.draft_rules == ()
    assert writer.saved == []


def test_cancelled_add_and_editor_cancel_do_not_save(
    qtbot, monkeypatch
) -> None:
    writer = RecordingWriter()
    rules = (ArtistAliasRule("Raw", "Canonical"),)
    dialog = ArtistAliasDialog(rules, writer)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(
        AliasRuleFormDialog,
        "get_rule",
        staticmethod(lambda *args: None),
    )

    qtbot.mouseClick(dialog.add_button, Qt.MouseButton.LeftButton)
    dialog.table.selectRow(0)
    qtbot.mouseClick(dialog.edit_button, Qt.MouseButton.LeftButton)
    dialog.reject()

    assert dialog.draft_rules == rules
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert writer.saved == []


def test_valid_unicode_rules_are_saved_and_dialog_accepts(qtbot) -> None:
    writer = RecordingWriter()
    rules = (
        ArtistAliasRule("トゲナシトゲアリ", "TOGENASHI TOGEARI"),
    )
    dialog = ArtistAliasDialog(rules, writer)
    qtbot.addWidget(dialog)

    dialog.save()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.saved_rules == rules
    assert writer.saved == [rules]


@pytest.mark.parametrize(
    "rules",
    [
        (
            ArtistAliasRule("A", "B"),
            ArtistAliasRule("A", "C"),
        ),
        (
            ArtistAliasRule("A", "B"),
            ArtistAliasRule("B", "C"),
        ),
        (
            ArtistAliasRule("A", "B"),
            ArtistAliasRule("B", "A"),
        ),
    ],
)
def test_invalid_rules_stay_open_and_are_not_persisted(
    qtbot, rules: tuple[ArtistAliasRule, ...]
) -> None:
    writer = RecordingWriter()
    dialog = ArtistAliasDialog(rules, writer)
    qtbot.addWidget(dialog)

    dialog.save()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.saved_rules is None
    assert dialog.error_label.text()
    assert writer.saved == []


def test_save_failure_keeps_dialog_open_and_shows_structured_error(qtbot) -> None:
    dialog = ArtistAliasDialog(
        (ArtistAliasRule("Raw", "Canonical"),),
        FailingWriter(),
    )
    qtbot.addWidget(dialog)

    dialog.save()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.saved_rules is None
    assert dialog.error_label.text() == "無法儲存藝人別名。"
    assert "settings_write_failed" in dialog.error_label.toolTip()


def test_rule_form_rejects_empty_values_without_closing(qtbot) -> None:
    dialog = AliasRuleFormDialog()
    qtbot.addWidget(dialog)

    dialog._validate_and_accept()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.error_label.text()

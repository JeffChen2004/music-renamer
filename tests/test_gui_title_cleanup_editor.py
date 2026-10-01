from __future__ import annotations

from dataclasses import replace
from unicodedata import normalize

import pytest
from PySide6.QtWidgets import QDialog

from music_renamer_core import (
    ArtistAliasRule,
    TitleCleanupRule,
    TitleCleanupRuleKind,
)
from music_renamer_gui.settings import (
    ApplicationSettings,
    ApplicationSettingsError,
)
from music_renamer_gui.title_cleanup_editor import (
    RULE_KIND_LABELS,
    TitleCleanupDialog,
    TitleCleanupRuleFormDialog,
)


def prefix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


class RecordingWriter:
    def __init__(self, settings: ApplicationSettings | None = None) -> None:
        self.settings = settings or ApplicationSettings()
        self.saved: list[tuple[TitleCleanupRule, ...]] = []

    def update_title_cleanup_rules(
        self, rules: tuple[TitleCleanupRule, ...]
    ) -> ApplicationSettings:
        normalized = tuple(rules)
        self.saved.append(normalized)
        self.settings = replace(self.settings, title_cleanup_rules=normalized)
        return self.settings


class FailingWriter(RecordingWriter):
    def update_title_cleanup_rules(
        self, rules: tuple[TitleCleanupRule, ...]
    ) -> ApplicationSettings:
        raise ApplicationSettingsError(
            "settings_write_failed",
            "replace denied",
        )


def test_dialog_copies_current_rules_and_displays_friendly_types(qtbot) -> None:
    rules = (prefix("【Official Music Video】"), suffix(" ending"))
    dialog = TitleCleanupDialog(rules, RecordingWriter())
    qtbot.addWidget(dialog)

    assert dialog.draft_rules == rules
    assert dialog.table.rowCount() == 2
    assert dialog.table.item(0, 0).text() == RULE_KIND_LABELS[rules[0].kind]
    assert dialog.table.item(0, 1).text() == rules[0].text
    assert dialog.table.item(1, 0).text() == RULE_KIND_LABELS[rules[1].kind]


def test_add_edit_and_remove_change_only_the_local_draft(qtbot) -> None:
    initial = (prefix("A"),)
    writer = RecordingWriter(ApplicationSettings(title_cleanup_rules=initial))
    dialog = TitleCleanupDialog(initial, writer)
    qtbot.addWidget(dialog)

    dialog.add_rule(suffix("B"))
    assert dialog.draft_rules == (prefix("A"), suffix("B"))
    dialog.table.selectRow(0)
    assert dialog.edit_selected_rule(prefix("Edited"))
    assert dialog.draft_rules == (prefix("Edited"), suffix("B"))
    dialog.table.selectRow(1)
    assert dialog.remove_selected_rule()

    assert dialog.draft_rules == (prefix("Edited"),)
    assert writer.saved == []
    assert writer.settings.title_cleanup_rules == initial


def test_up_down_ordering_and_boundary_state(qtbot) -> None:
    rules = (prefix("A"), prefix("B"), prefix("C"))
    dialog = TitleCleanupDialog(rules, RecordingWriter())
    qtbot.addWidget(dialog)

    dialog.table.selectRow(1)
    assert dialog.move_selected_up()
    assert dialog.draft_rules == (prefix("B"), prefix("A"), prefix("C"))
    assert not dialog.up_button.isEnabled()
    assert not dialog.move_selected_up()

    dialog = TitleCleanupDialog(rules, RecordingWriter())
    qtbot.addWidget(dialog)
    dialog.table.selectRow(1)
    assert dialog.move_selected_down()
    assert dialog.draft_rules == (prefix("A"), prefix("C"), prefix("B"))
    assert not dialog.down_button.isEnabled()
    assert not dialog.move_selected_down()


@pytest.mark.parametrize(
    ("rules", "expected_code"),
    [
        ((prefix(""),), "empty_text"),
        ((prefix("   "),), "whitespace_text"),
        ((prefix("X"), prefix("X")), "duplicate_rule"),
        ((suffix("X"), suffix("X")), "duplicate_rule"),
        (
            (
                prefix(normalize("NFD", "Café")),
                prefix(normalize("NFC", "Café")),
            ),
            "duplicate_rule",
        ),
    ],
)
def test_invalid_draft_stays_open_and_is_not_persisted(
    qtbot,
    rules: tuple[TitleCleanupRule, ...],
    expected_code: str,
) -> None:
    writer = RecordingWriter()
    dialog = TitleCleanupDialog(rules, writer)
    qtbot.addWidget(dialog)

    dialog.save()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.saved_rules is None
    assert writer.saved == []
    assert expected_code in dialog.error_label.toolTip()


def test_same_text_with_different_kinds_and_unicode_order_can_be_saved(qtbot) -> None:
    rules = (
        prefix("【公式】"),
        suffix("【公式】"),
        prefix("トゲナシトゲアリ："),
    )
    writer = RecordingWriter(
        ApplicationSettings(
            artist_aliases=(ArtistAliasRule("Raw", "Canonical"),)
        )
    )
    dialog = TitleCleanupDialog(rules, writer)
    qtbot.addWidget(dialog)

    dialog.save()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.saved_rules == rules
    assert writer.saved == [rules]
    assert writer.settings.artist_aliases == (
        ArtistAliasRule("Raw", "Canonical"),
    )
    assert writer.settings.title_cleanup_rules == rules


def test_rule_form_uses_core_validation_for_required_text(qtbot) -> None:
    dialog = TitleCleanupRuleFormDialog()
    qtbot.addWidget(dialog)
    dialog.text_edit.setText("   ")

    dialog._validate_and_accept()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "空白" in dialog.error_label.text()
    dialog.text_edit.setText("【Official Music Video】")
    dialog._validate_and_accept()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_cancel_discards_draft_without_calling_writer(qtbot) -> None:
    initial = (prefix("Initial"),)
    writer = RecordingWriter(ApplicationSettings(title_cleanup_rules=initial))
    dialog = TitleCleanupDialog(initial, writer)
    qtbot.addWidget(dialog)
    dialog.add_rule(suffix("Draft"))

    dialog.reject()

    assert dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.saved_rules is None
    assert writer.saved == []
    assert writer.settings.title_cleanup_rules == initial


def test_save_failure_keeps_dialog_open_and_preserves_draft(qtbot) -> None:
    rules = (prefix("Official"),)
    dialog = TitleCleanupDialog(rules, FailingWriter())
    qtbot.addWidget(dialog)

    dialog.save()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.saved_rules is None
    assert dialog.draft_rules == rules
    assert "無法儲存" in dialog.error_label.text()
    assert "settings_write_failed" in dialog.error_label.toolTip()

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit

from music_renamer_core import (
    ExecutionResult,
    SUPPORTED_TEMPLATE_FIELDS,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TemplateValidationIssue,
    TemplateValidationResult,
    TransactionOutcome,
)
from music_renamer_gui.format_editor import OPTIONAL_CLOSING, OPTIONAL_OPENING
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.workers import ScanResult


def test_common_and_all_supported_field_buttons_exist(qtbot) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)

    assert {
        "artist",
        "title",
        "album",
        "track_number",
        "date",
        "playlist_title",
        "playlist_index",
    }.issubset(window.format_editor.field_buttons)
    assert set(window.format_editor.field_buttons) == set(SUPPORTED_TEMPLATE_FIELDS)


def test_field_button_inserts_at_cursor_and_returns_focus(
    qtbot, monkeypatch
) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    focused_widgets = []
    original_set_focus = QLineEdit.setFocus

    def record_focus(widget, *args) -> None:
        focused_widgets.append(widget)
        original_set_focus(widget, *args)

    monkeypatch.setattr(QLineEdit, "setFocus", record_focus)
    window.template_edit.setText("AB")
    window.template_edit.setCursorPosition(1)

    qtbot.mouseClick(
        window.format_editor.field_buttons["artist"],
        Qt.MouseButton.LeftButton,
    )

    assert window.template_edit.text() == "A{artist}B"
    assert window.template_edit.cursorPosition() == len("A{artist}")
    assert focused_widgets[-1] is window.template_edit


def test_field_button_replaces_selection(qtbot) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    window.template_edit.setText("before OLD after")
    window.template_edit.setSelection(len("before "), len("OLD"))

    qtbot.mouseClick(
        window.format_editor.field_buttons["title"],
        Qt.MouseButton.LeftButton,
    )

    assert window.template_edit.text() == "before {title} after"
    assert window.template_edit.cursorPosition() == len("before {title}")


@pytest.mark.parametrize(
    ("pair", "expected"),
    [
        ("【】", "A【】B"),
        ("[]", "A[]B"),
        ("()", "A()B"),
        ("「」", "A「」B"),
        ("『』", "A『』B"),
    ],
)
def test_bracket_button_inserts_pair_at_cursor_with_cursor_inside(
    qtbot,
    pair: str,
    expected: str,
) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    window.template_edit.setText("AB")
    window.template_edit.setCursorPosition(1)

    qtbot.mouseClick(
        window.format_editor.bracket_buttons[pair],
        Qt.MouseButton.LeftButton,
    )

    assert window.template_edit.text() == expected
    assert window.template_edit.cursorPosition() == 2


def test_bracket_button_wraps_selection_and_returns_focus(
    qtbot,
    monkeypatch,
) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    focused_widgets = []
    original_set_focus = QLineEdit.setFocus

    def record_focus(widget, *args) -> None:
        focused_widgets.append(widget)
        original_set_focus(widget, *args)

    monkeypatch.setattr(QLineEdit, "setFocus", record_focus)
    window.template_edit.setText("before {artist} after")
    selection_start = len("before ")
    window.template_edit.setSelection(selection_start, len("{artist}"))

    qtbot.mouseClick(
        window.format_editor.bracket_buttons["【】"],
        Qt.MouseButton.LeftButton,
    )

    assert window.template_edit.text() == "before 【{artist}】 after"
    assert window.template_edit.cursorPosition() == len("before 【{artist}】")
    assert window.template_edit.selectedText() == ""
    assert focused_widgets[-1] is window.template_edit


def test_square_brackets_are_literal_and_keep_core_validation_valid(qtbot) -> None:
    controller = ApplicationController()
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.template_edit.setText("{artist}")
    window.template_edit.setCursorPosition(len("{artist}"))

    qtbot.mouseClick(
        window.format_editor.bracket_buttons["[]"],
        Qt.MouseButton.LeftButton,
    )

    assert controller.template_text == "{artist}[]"
    assert controller.template_validation.is_valid
    assert window.template_validation_label.text() == "格式有效"
    assert "{}" not in window.format_editor.bracket_buttons


def test_inline_validation_uses_controller_core_result(qtbot, tmp_path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    window = MainWindow(controller)
    qtbot.addWidget(window)

    assert window.template_validation_label.text() == "格式有效"
    assert window.scan_button.isEnabled()

    window.template_edit.setText("{artist_name}")

    assert controller.template_validation.issues[0].code == "unknown_placeholder"
    assert window.template_validation_label.text() == "格式中含有未知欄位。"
    assert not window.scan_button.isEnabled()
    assert not window.rename_button.isEnabled()

    window.template_edit.setText("{artist")

    assert controller.template_validation.issues[0].code == "malformed_template"
    assert window.template_validation_label.text() == "格式語法不正確。"
    assert not window.scan_button.isEnabled()

    window.template_edit.setText("【{artist}】 {title}")

    assert controller.template_validation.is_valid
    assert window.template_validation_label.text() == "格式有效"
    assert window.scan_button.isEnabled()


def test_help_explains_extension_and_examples(qtbot) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)

    help_text = window.format_editor.help_label.text()
    assert "原始 .opus / .m4a 副檔名會自動保留。" in help_text
    assert "{artist} - {title}" in help_text
    assert "【{artist}】 {title}" in help_text
    assert "{track_number}. 【{artist}】 {title}" in help_text
    assert "{title}{% optional %} ({album}){% endoptional %}" in help_text
    assert "有專輯時為 Title (Album)，缺少專輯時為 Title。" in help_text
    assert "前導空格、括號與分隔符號" in help_text


@pytest.mark.parametrize(
    "selected",
    [
        "text",
        "日本語「曲」",
        " ({album})",
        " - [{album}]",
    ],
)
def test_optional_button_wraps_selection_exactly(
    qtbot,
    selected: str,
) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    original = "before" + selected + "after"
    window.template_edit.setText(original)
    window.template_edit.setSelection(len("before"), len(selected))

    qtbot.mouseClick(
        window.format_editor.optional_button,
        Qt.MouseButton.LeftButton,
    )

    expected = (
        "before" + OPTIONAL_OPENING + selected + OPTIONAL_CLOSING + "after"
    )
    assert window.template_edit.text() == expected
    assert window.template_edit.cursorPosition() == len(
        "before" + OPTIONAL_OPENING + selected + OPTIONAL_CLOSING
    )
    assert window.template_edit.selectedText() == ""


def test_optional_button_without_selection_inserts_empty_block_at_cursor(
    qtbot,
    tmp_path,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.template_edit.setText("{title}")
    window.template_edit.setCursorPosition(len("{title}"))

    qtbot.mouseClick(
        window.format_editor.optional_button,
        Qt.MouseButton.LeftButton,
    )

    assert window.template_edit.text() == (
        "{title}" + OPTIONAL_OPENING + OPTIONAL_CLOSING
    )
    assert window.template_edit.cursorPosition() == len(
        "{title}" + OPTIONAL_OPENING
    )
    assert not controller.template_validation.is_valid
    assert controller.template_validation.issues[0].code == (
        "optional_segment_no_placeholder"
    )
    assert window.template_validation_label.text() == (
        "Optional 區段內至少需要一個欄位。"
    )
    assert not window.scan_button.isEnabled()
    assert not window.rename_button.isEnabled()


def test_optional_button_returns_focus_to_template_edit(
    qtbot,
    monkeypatch,
) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    focused_widgets = []
    original_set_focus = QLineEdit.setFocus

    def record_focus(widget, *args) -> None:
        focused_widgets.append(widget)
        original_set_focus(widget, *args)

    monkeypatch.setattr(QLineEdit, "setFocus", record_focus)
    window.template_edit.setText("{title} ({album})")
    window.template_edit.setSelection(len("{title}"), len(" ({album})"))

    qtbot.mouseClick(
        window.format_editor.optional_button,
        Qt.MouseButton.LeftButton,
    )

    assert focused_widgets[-1] is window.template_edit


def test_empty_optional_block_recovers_through_existing_field_insertion(
    qtbot,
    tmp_path,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.template_edit.setText("{title}")
    window.template_edit.setCursorPosition(len("{title}"))
    qtbot.mouseClick(
        window.format_editor.optional_button,
        Qt.MouseButton.LeftButton,
    )

    qtbot.mouseClick(
        window.format_editor.field_buttons["album"],
        Qt.MouseButton.LeftButton,
    )

    assert window.template_edit.text() == (
        "{title}{% optional %}{album}{% endoptional %}"
    )
    assert controller.template_validation.is_valid
    assert window.template_validation_label.text() == "格式有效"
    assert window.scan_button.isEnabled()
    assert not window.rename_button.isEnabled()


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("malformed_optional_syntax", "Optional 語法格式不正確。"),
        ("unexpected_optional_end", "發現多餘的 Optional 結束標記。"),
        ("unterminated_optional_segment", "Optional 區段沒有正確結束。"),
        (
            "nested_optional_not_supported",
            "Optional 區段目前不支援巢狀使用。",
        ),
        (
            "optional_segment_no_placeholder",
            "Optional 區段內至少需要一個欄位。",
        ),
        (
            "optional_template_has_no_base",
            "檔名格式不能只有 Optional 區段。",
        ),
    ],
)
def test_optional_validation_issue_codes_have_friendly_messages(
    qtbot,
    code: str,
    expected: str,
) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)
    validation = TemplateValidationResult(
        is_valid=False,
        used_fields=(),
        issues=(TemplateValidationIssue(code, "internal message"),),
    )

    window.format_editor.set_validation(validation)

    assert window.template_validation_label.text() == expected
    assert f"{code}: {expected}" in window.template_validation_label.toolTip()


def test_optional_insertion_uses_existing_invalidation_and_preserves_undo(
    qtbot,
    tmp_path,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.set_template_text("{title} ({album})")
    plan = RenamePlan(
        (
            RenamePlanItem(
                source_path=tmp_path / "old.opus",
                destination_path=tmp_path / "new.opus",
                metadata=None,
                status=RenameStatus.READY,
            ),
        )
    )
    controller.accept_plan(plan, revision=controller.input_revision)
    now = datetime.now(timezone.utc)
    execution = ExecutionResult(
        uuid4(),
        plan.plan_id,
        now,
        now,
        TransactionOutcome.SUCCEEDED,
        (),
    )
    controller.record_execution_result(execution)
    revision = controller.input_revision
    window = MainWindow(controller)
    qtbot.addWidget(window)
    selection_start = len("{title}")
    window.template_edit.setSelection(selection_start, len(" ({album})"))

    qtbot.mouseClick(
        window.format_editor.optional_button,
        Qt.MouseButton.LeftButton,
    )

    assert controller.template_text == (
        "{title}{% optional %} ({album}){% endoptional %}"
    )
    assert controller.template_validation.is_valid
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert window.preview_model.rowCount() == 0
    assert not window.rename_button.isEnabled()
    assert controller.undoable_execution is execution
    assert window.undo_button.isEnabled()


def test_template_edit_clears_preview_without_creating_gui_plan(qtbot, tmp_path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = RenamePlan(
        (
            RenamePlanItem(
                source_path=tmp_path / "old.opus",
                destination_path=tmp_path / "new.opus",
                metadata=None,
                status=RenameStatus.READY,
            ),
        )
    )
    controller.accept_plan(plan, revision=controller.input_revision)
    window = MainWindow(controller)
    qtbot.addWidget(window)
    assert window.preview_model.rowCount() == 1

    qtbot.mouseClick(
        window.format_editor.field_buttons["album"],
        Qt.MouseButton.LeftButton,
    )

    assert controller.active_plan is None
    assert window.preview_model.rowCount() == 0
    assert window.summary_label.text() == "尚無預覽"
    assert not window.rename_button.isEnabled()


def test_bracket_insertion_uses_existing_invalidation_and_preserves_undo(
    qtbot,
    tmp_path,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.set_template_text("{artist}")
    plan = RenamePlan(
        (
            RenamePlanItem(
                source_path=tmp_path / "old.opus",
                destination_path=tmp_path / "new.opus",
                metadata=None,
                status=RenameStatus.READY,
            ),
        )
    )
    controller.accept_plan(plan, revision=controller.input_revision)
    now = datetime.now(timezone.utc)
    execution = ExecutionResult(
        uuid4(),
        plan.plan_id,
        now,
        now,
        TransactionOutcome.SUCCEEDED,
        (),
    )
    controller.record_execution_result(execution)
    revision = controller.input_revision
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.template_edit.setCursorPosition(0)

    qtbot.mouseClick(
        window.format_editor.bracket_buttons["()"],
        Qt.MouseButton.LeftButton,
    )

    assert controller.template_text == "(){artist}"
    assert controller.template_validation.is_valid
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert window.preview_model.rowCount() == 0
    assert not window.rename_button.isEnabled()
    assert controller.undoable_execution is execution
    assert window.undo_button.isEnabled()


class _CapturingScanRunner:
    def __init__(self) -> None:
        self.request = None
        self.callback = None

    def submit(self, request, on_result) -> None:
        self.request = request
        self.callback = on_result


def test_formal_preview_still_arrives_from_scan_runner(qtbot, tmp_path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    runner = _CapturingScanRunner()
    window = MainWindow(controller, scan_runner=runner)
    qtbot.addWidget(window)
    window.template_edit.setText("【{artist}】 {title}")

    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)

    assert runner.request is not None
    assert runner.request.template_text == "【{artist}】 {title}"
    assert controller.active_plan is None
    assert window.preview_model.rowCount() == 0

    plan = RenamePlan(())
    runner.callback(
        ScanResult(
            runner.request.task_id,
            runner.request.revision,
            (),
            plan,
        )
    )
    assert controller.active_plan is plan

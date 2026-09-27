from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit

from music_renamer_core import (
    SUPPORTED_TEMPLATE_FIELDS,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
)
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


def test_inline_validation_uses_controller_core_result(qtbot, tmp_path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    window = MainWindow(controller)
    qtbot.addWidget(window)

    assert window.template_validation_label.text() == "Valid format"
    assert window.scan_button.isEnabled()

    window.template_edit.setText("{artist_name}")

    assert controller.template_validation.issues[0].code == "unknown_placeholder"
    assert window.template_validation_label.text() == "Unknown field in format."
    assert not window.scan_button.isEnabled()
    assert not window.rename_button.isEnabled()

    window.template_edit.setText("{artist")

    assert controller.template_validation.issues[0].code == "malformed_template"
    assert window.template_validation_label.text() == "Malformed template."
    assert not window.scan_button.isEnabled()

    window.template_edit.setText("【{artist}】 {title}")

    assert controller.template_validation.is_valid
    assert window.template_validation_label.text() == "Valid format"
    assert window.scan_button.isEnabled()


def test_help_explains_extension_and_examples(qtbot) -> None:
    window = MainWindow(ApplicationController())
    qtbot.addWidget(window)

    help_text = window.format_editor.help_label.text()
    assert "Original .opus / .m4a extension is preserved automatically." in help_text
    assert "{artist} - {title}" in help_text
    assert "【{artist}】 {title}" in help_text
    assert "{track_number}. 【{artist}】 {title}" in help_text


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
    assert window.summary_label.text() == "No preview"
    assert not window.rename_button.isEnabled()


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

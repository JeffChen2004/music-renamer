from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt

from music_renamer_gui.controller import DEFAULT_TEMPLATE, ApplicationController
from music_renamer_gui.main_window import MainWindow


def test_window_can_instantiate_with_safe_defaults(qtbot) -> None:
    controller = ApplicationController()
    window = MainWindow(controller)
    qtbot.addWidget(window)

    assert window.template_edit.text() == DEFAULT_TEMPLATE
    assert window.summary_label.text() == "No preview"
    assert not window.rename_button.isEnabled()
    assert not window.undo_button.isEnabled()
    assert not window.scan_button.isEnabled()


def test_browse_updates_controller_and_view(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    controller = ApplicationController()
    window = MainWindow(controller)
    qtbot.addWidget(window)
    monkeypatch.setattr(
        "music_renamer_gui.main_window.QFileDialog.getExistingDirectory",
        lambda *args: str(tmp_path),
    )

    qtbot.mouseClick(window.browse_button, Qt.MouseButton.LeftButton)

    assert controller.selected_folder == tmp_path
    assert controller.input_revision == 1
    assert window.folder_path_edit.text() == str(tmp_path)
    assert window.scan_button.isEnabled()


def test_template_edit_updates_controller_and_revision(qtbot) -> None:
    controller = ApplicationController()
    window = MainWindow(controller)
    qtbot.addWidget(window)

    window.template_edit.setText("{title}")

    assert controller.template_text == "{title}"
    assert controller.input_revision == 1
    assert not window.rename_button.isEnabled()


def test_scan_enablement_tracks_folder_and_template(qtbot, tmp_path: Path) -> None:
    controller = ApplicationController()
    window = MainWindow(controller)
    qtbot.addWidget(window)

    controller.select_folder(tmp_path)
    window.render_state()
    assert window.scan_button.isEnabled()

    window.template_edit.setText("")
    assert not window.scan_button.isEnabled()


def test_scan_button_previews_empty_folder(qtbot, tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    window = MainWindow(controller)
    qtbot.addWidget(window)

    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: controller.active_plan is not None)
    assert controller.active_plan.items == ()
    assert window.summary_label.text().startswith("0 files")
    assert window.batch_message_label.text() == "No supported .opus or .m4a files found."
    assert not window.rename_button.isEnabled()

"""Minimal Qt Widgets shell for Music Renamer."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .controller import ApplicationController


class MainWindow(QMainWindow):
    def __init__(self, controller: ApplicationController) -> None:
        super().__init__()
        self.controller = controller
        self.setWindowTitle("Music Renamer")
        self.resize(900, 560)

        self.folder_path_edit = QLineEdit()
        self.folder_path_edit.setReadOnly(True)
        self.folder_path_edit.setPlaceholderText("Select a folder containing audio files")
        self.browse_button = QPushButton("Browse…")

        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("Filename template")
        self.scan_button = QPushButton("Scan / Refresh Preview")

        self.preview_placeholder = QFrame()
        self.preview_placeholder.setFrameShape(QFrame.Shape.StyledPanel)
        self.preview_placeholder.setMinimumHeight(260)
        preview_layout = QVBoxLayout(self.preview_placeholder)
        preview_label = QLabel("Preview table will appear here in Phase B")
        preview_layout.addStretch()
        preview_layout.addWidget(
            preview_label,
            alignment=Qt.AlignmentFlag.AlignCenter,
        )
        preview_layout.addStretch()

        self.summary_label = QLabel()
        self.rename_button = QPushButton("Rename")
        self.undo_button = QPushButton("Undo")

        central = QWidget()
        root_layout = QVBoxLayout(central)

        folder_layout = QHBoxLayout()
        folder_layout.addWidget(QLabel("Folder:"))
        folder_layout.addWidget(self.folder_path_edit, stretch=1)
        folder_layout.addWidget(self.browse_button)
        root_layout.addLayout(folder_layout)

        template_layout = QHBoxLayout()
        template_layout.addWidget(QLabel("Filename template:"))
        template_layout.addWidget(self.template_edit, stretch=1)
        template_layout.addWidget(self.scan_button)
        root_layout.addLayout(template_layout)

        root_layout.addWidget(self.preview_placeholder, stretch=1)

        footer_layout = QHBoxLayout()
        footer_layout.addWidget(self.summary_label, stretch=1)
        footer_layout.addWidget(self.undo_button)
        footer_layout.addWidget(self.rename_button)
        root_layout.addLayout(footer_layout)

        self.setCentralWidget(central)

        self.browse_button.clicked.connect(self._browse_folder)
        self.template_edit.textChanged.connect(self._template_changed)
        self.scan_button.clicked.connect(self._preview_requested)
        self.render_state()

    def render_state(self) -> None:
        ui_state = self.controller.derive_ui_state()
        folder_text = (
            "" if self.controller.selected_folder is None else str(self.controller.selected_folder)
        )
        if self.folder_path_edit.text() != folder_text:
            self.folder_path_edit.setText(folder_text)
        if self.template_edit.text() != self.controller.template_text:
            blocker = QSignalBlocker(self.template_edit)
            self.template_edit.setText(self.controller.template_text)
            del blocker

        self.browse_button.setEnabled(ui_state.browse_enabled)
        self.scan_button.setEnabled(ui_state.scan_enabled)
        self.rename_button.setEnabled(ui_state.rename_enabled)
        self.undo_button.setEnabled(ui_state.undo_enabled)
        self.template_edit.setEnabled(ui_state.template_enabled)
        self.summary_label.setText(self.controller.batch_message)
        self.statusBar().showMessage(ui_state.busy_message)

    def _browse_folder(self) -> None:
        initial = (
            ""
            if self.controller.selected_folder is None
            else str(self.controller.selected_folder)
        )
        selected = QFileDialog.getExistingDirectory(
            self,
            "Select music folder",
            initial,
        )
        if not selected:
            return
        self.controller.select_folder(Path(selected))
        self.render_state()

    def _template_changed(self, text: str) -> None:
        self.controller.set_template_text(text)
        self.render_state()

    def _preview_requested(self) -> None:
        self.controller.request_preview_placeholder()
        self.render_state()

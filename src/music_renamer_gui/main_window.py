"""Minimal Qt Widgets shell for Music Renamer."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .controller import ApplicationController
from .table_model import PreviewTableModel
from .workers import ScanFailure, ScanResult, ScanRunner, ThreadPoolScanRunner


class MainWindow(QMainWindow):
    def __init__(
        self,
        controller: ApplicationController,
        *,
        scan_runner: ScanRunner | None = None,
    ) -> None:
        super().__init__()
        self.controller = controller
        self.scan_runner = scan_runner or ThreadPoolScanRunner()
        self.setWindowTitle("Music Renamer")
        self.resize(900, 560)

        self.folder_path_edit = QLineEdit()
        self.folder_path_edit.setReadOnly(True)
        self.folder_path_edit.setPlaceholderText("Select a folder containing audio files")
        self.browse_button = QPushButton("Browse…")

        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("Filename template")
        self.scan_button = QPushButton("Scan / Refresh Preview")

        self.preview_model = PreviewTableModel()
        self.preview_table = QTableView()
        self.preview_table.setModel(self.preview_model)
        self.preview_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.preview_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.preview_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive
        )
        self.preview_table.horizontalHeader().setStretchLastSection(True)

        self.summary_label = QLabel()
        self.batch_message_label = QLabel()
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

        root_layout.addWidget(self.preview_table, stretch=1)

        root_layout.addWidget(self.batch_message_label)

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
        self.preview_model.set_plan(self.controller.active_plan)
        self.summary_label.setText(self.controller.preview_summary)
        self.batch_message_label.setText(self.controller.batch_message)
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
        request = self.controller.begin_scan()
        if request is None:
            return
        self.render_state()
        try:
            self.scan_runner.submit(request, self._scan_completed)
        except Exception as exc:
            self._scan_completed(
                ScanResult(
                    request.task_id,
                    request.revision,
                    failure=ScanFailure(type(exc).__name__, str(exc) or type(exc).__name__),
                )
            )

    def _scan_completed(self, result: ScanResult) -> None:
        self.controller.finish_scan(result)
        self.render_state()

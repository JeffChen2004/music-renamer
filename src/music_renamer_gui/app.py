"""Qt application entry point."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from PySide6.QtWidgets import QApplication

from .controller import ApplicationController
from .main_window import MainWindow


def main(argv: Sequence[str] | None = None) -> int:
    """Create and run the desktop application."""

    arguments = list(sys.argv if argv is None else argv)
    application = QApplication(arguments)
    application.setApplicationName("Music Renamer")
    controller = ApplicationController()
    window = MainWindow(controller)
    window.show()
    return application.exec()

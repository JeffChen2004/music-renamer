"""Qt application entry point."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from PySide6.QtWidgets import QApplication

from .controller import ApplicationController
from .main_window import MainWindow
from .settings import (
    ArtistAliasSettingsError,
    ArtistAliasSettingsStore,
    StartupAliasSettings,
    load_startup_aliases,
)


def main(argv: Sequence[str] | None = None) -> int:
    """Create and run the desktop application."""

    arguments = list(sys.argv if argv is None else argv)
    application = QApplication(arguments)
    application.setApplicationName("Music Renamer 音樂檔名整理工具")
    settings_store: ArtistAliasSettingsStore | None
    try:
        settings_store = ArtistAliasSettingsStore()
        startup = load_startup_aliases(settings_store)
    except ArtistAliasSettingsError as exc:
        settings_store = None
        startup = StartupAliasSettings((), exc)
    warning_details = (
        None
        if startup.warning is None
        else f"{startup.warning.code}: {startup.warning}"
    )
    controller = ApplicationController(
        artist_alias_rules=startup.rules,
        settings_warning_details=warning_details,
    )
    window = MainWindow(controller, alias_settings=settings_store)
    window.show()
    return application.exec()

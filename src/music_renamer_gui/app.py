"""Qt application entry point."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from PySide6.QtWidgets import QApplication

from .controller import ApplicationController, NamingReadiness
from .main_window import MainWindow
from .settings import (
    ApplicationSettings,
    ApplicationSettingsError,
    ApplicationSettingsStore,
    ArtistAliasSettingsStore,
    StartupApplicationSettings,
    load_startup_settings,
)


def main(argv: Sequence[str] | None = None) -> int:
    """Create and run the desktop application."""

    arguments = list(sys.argv if argv is None else argv)
    application = QApplication(arguments)
    application.setApplicationName("Music Renamer 音樂檔名整理工具")
    alias_settings: ArtistAliasSettingsStore | None
    title_cleanup_settings: ApplicationSettingsStore | None
    try:
        settings_store = ApplicationSettingsStore()
        startup = load_startup_settings(settings_store)
        alias_settings = ArtistAliasSettingsStore(
            application_store=settings_store
        )
        title_cleanup_settings = settings_store
    except ApplicationSettingsError as exc:
        alias_settings = None
        title_cleanup_settings = None
        startup = StartupApplicationSettings(ApplicationSettings(), exc)
    warning_details = (
        None
        if startup.warning is None
        else f"{startup.warning.code}: {startup.warning}"
    )
    controller = ApplicationController(
        application_settings=startup.settings,
        settings_warning_details=warning_details,
        naming_readiness=NamingReadiness.PENDING,
    )
    window = MainWindow(
        controller,
        alias_settings=alias_settings,
        title_cleanup_settings=title_cleanup_settings,
        extraction_settings=title_cleanup_settings,
    )
    window.start_naming_startup()
    window.show()
    return application.exec()

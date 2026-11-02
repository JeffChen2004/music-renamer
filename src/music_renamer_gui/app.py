"""Qt application entry point."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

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


def _existing_absolute_directory(value: str) -> Path:
    path = Path(value)
    try:
        valid = path.is_absolute() and path.is_dir()
    except (OSError, ValueError):
        valid = False
    if not valid:
        raise argparse.ArgumentTypeError("--folder requires an existing absolute directory")
    return path


def main(argv: Sequence[str] | None = None) -> int:
    """Create and run the desktop application."""

    arguments = list(sys.argv if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog=arguments[0] if arguments else "music-renamer", allow_abbrev=False,
    )
    parser.add_argument("--folder", type=_existing_absolute_directory,
                        help="Select an existing absolute directory; do not scan or rename")
    options = parser.parse_args(arguments[1:])
    application = QApplication(arguments[:1])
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
    if options.folder is not None:
        # Fresh controller: no media task/dialog exists yet. Selection does not
        # start a scan or change naming readiness; normal startup owns that gate.
        controller.select_folder(options.folder)
    window = MainWindow(
        controller,
        alias_settings=alias_settings,
        title_cleanup_settings=title_cleanup_settings,
        extraction_settings=title_cleanup_settings,
    )
    window.start_naming_startup()
    window.show()
    return application.exec()

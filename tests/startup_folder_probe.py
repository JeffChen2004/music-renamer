"""Subprocess-only native GUI acceptance instrumentation, copied as sitecustomize.

No production import of this module. Uses a fake read-only naming runner and
forbids planning/mutation/persistence; artifacts go only to the test root.
"""
import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from music_renamer_core import NamingLibraryStore, RenamePlanner, RenameExecutor, UndoExecutor
from music_renamer_gui import app
from music_renamer_gui.controller import BusyTask, NamingReadiness
from music_renamer_gui.naming_application import NamingApplicationHost
from music_renamer_gui.naming_binding import MissingNamingBinding, NamingBindingStore
from music_renamer_core.naming_library import NamingLibrary
from music_renamer_core.naming_library_store import LoadedNamingLibrary, LibraryToken
from music_renamer_gui.naming_session import Outcome, StoreResult


def forbidden(*args, **kwargs):
    raise AssertionError("B1 unexpectedly attempted planning, mutation or persistence")


for owner, method in ((RenamePlanner, "plan"), (RenameExecutor, "execute"),
                      (UndoExecutor, "undo"), (NamingLibraryStore, "initialize"),
                      (NamingLibraryStore, "save"), (NamingBindingStore, "save"),
                      (NamingApplicationHost, "adopt_library_connection"),
                      (NamingApplicationHost, "adopt_selection_sources")):
    setattr(owner, method, forbidden)


class Runner:
    def submit(self, request, cancellation, callback):
        QTimer.singleShot(0, lambda: callback(StoreResult(
            request, Outcome.READ_ONLY, LoadedNamingLibrary(
                NamingLibrary(), LibraryToken(request.path, 0, "a" * 64)))))


class Window(app.MainWindow):
    def __init__(self, *args, **kwargs):
        class NoMediaRunner:
            submit = staticmethod(forbidden)
        super().__init__(*args, scan_runner=NoMediaRunner(),
                         operation_runner=NoMediaRunner(), **kwargs)

    def start_naming_startup(self):
        super().start_naming_startup(runner=Runner())
        self.naming_host.changed.connect(self.schedule_verification)

    def schedule_verification(self):
        if self.isVisible() and self.controller.naming_readiness is NamingReadiness.CATALOG_READY:
            QTimer.singleShot(0, self.verify)

    def show(self):
        super().show()
        self.schedule_verification()
        QTimer.singleShot(10000, lambda: QGuiApplication.exit(2) if self.isVisible() else None)

    def verify(self):
        result = Path(os.environ["MUSIC_RENAMER_B1_RESULT"])
        try:
            controller = self.controller
            expected = os.environ["MUSIC_RENAMER_B1_FOLDER"]
            assert self.folder_path_edit.text() == expected
            assert controller.naming_readiness is NamingReadiness.CATALOG_READY
            assert controller.busy_task is BusyTask.NONE and controller.active_plan is None
            assert controller.latest_execution is None and controller.latest_undo is None
            assert not self.rename_button.isEnabled() and not self.undo_button.isEnabled()
            assert self.grab().save(str(result.with_suffix(".png")))
            self.close()
            assert not self.isVisible()
            result.write_text(json.dumps(dict(platform=QGuiApplication.platformName(),
                folder=expected, closed=True, no_operations=True,
                argv=sys.argv[1:],
                logical_dpi=self.screen().logicalDotsPerInch(),
                device_pixel_ratio=self.devicePixelRatioF()), ensure_ascii=False), encoding="utf-8")
        except BaseException:
            import traceback
            result.write_text(traceback.format_exc(), encoding="utf-8")
            QGuiApplication.exit(1)


if os.environ.get('MUSIC_RENAMER_B1_CAPTURE_ONLY') == '1':
    def capture(argv=None):
        import ctypes
        command_line = ctypes.windll.kernel32.GetCommandLineW
        command_line.restype = ctypes.c_wchar_p
        Path(os.environ['MUSIC_RENAMER_B1_RESULT']).write_text(json.dumps(dict(
            argv=sys.argv[1:], executable=sys.executable, cwd=os.getcwd(),
            raw_command_line=command_line()
        ), ensure_ascii=False), encoding='utf-8')
        return 0
    app.main = capture
else:
    app.MainWindow = Window

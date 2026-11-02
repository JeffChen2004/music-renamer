"""B1 startup selection only: no media, persistence or automatic planning."""
from pathlib import Path
import os
import subprocess
import json

import pytest

from music_renamer_core import NamingLibraryStore, RenameExecutor, RenamePlanner, UndoExecutor
from music_renamer_gui import app
from music_renamer_gui.controller import BusyTask, NamingReadiness
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_application import NamingApplicationHost
from music_renamer_gui.naming_binding import MissingNamingBinding, NamingBindingStore
from test_gui_naming_startup import Runner, shared, library


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        directory = tmp_path / key
        directory.mkdir()
        monkeypatch.setenv(key, str(directory))
    return tmp_path


@pytest.mark.parametrize("invalid", ["missing", "file", "relative", "value", "unknown", "abbreviation", "nul"])
def test_invalid_arguments_fail_before_gui_or_settings(monkeypatch, isolated, capsys, invalid):
    path = isolated / "file"
    path.touch()
    arguments = {
        "missing": ["--folder", str(isolated / "absent")],
        "file": ["--folder", str(path)],
        "relative": ["--folder", "."],
        "value": ["--folder"],
        "unknown": ["--not-an-option"],
        "abbreviation": ["--fold", str(isolated)],
        "nul": ["--folder", "\0"],
    }[invalid]
    def forbidden(*args, **kwargs):
        pytest.fail("invalid arguments must not initialize GUI/settings")
    monkeypatch.setattr(app, "QApplication", forbidden)
    monkeypatch.setattr(app, "ApplicationSettingsStore", forbidden)
    cwd = Path.cwd()
    before = set(isolated.rglob("*"))
    with pytest.raises(SystemExit) as error:
        app.main(["music-renamer", *arguments])
    assert error.value.code == 2
    assert "error:" in capsys.readouterr().err
    assert Path.cwd() == cwd
    assert set(isolated.rglob("*")) == before


@pytest.mark.parametrize("startup", ["pending", "legacy", "shared_pending", "shared_ready", "blocked"])
@pytest.mark.parametrize("with_folder", [False, True])
def test_entrypoint_preserves_startup_and_only_selects_folder(qtbot, monkeypatch, isolated, startup, with_folder):
    folder = isolated / "中文 空白 & (歌曲) ! 100% ^"
    folder.mkdir()
    runner = Runner()
    windows = []
    def forbidden(*args, **kwargs):
        pytest.fail("startup must not plan, mutate, save or adopt")
    for owner, method in ((RenamePlanner, "plan"), (RenameExecutor, "execute"),
                          (UndoExecutor, "undo"), (NamingLibraryStore, "save"),
                          (NamingLibraryStore, "initialize"), (NamingBindingStore, "save"),
                          (NamingApplicationHost, "adopt_library_connection"),
                          (NamingApplicationHost, "adopt_selection_sources")):
        monkeypatch.setattr(owner, method, forbidden)
    class NoMediaRunner:
        submit = staticmethod(forbidden)
    def make_window(controller, **kwargs):
        assert controller.naming_readiness is NamingReadiness.PENDING
        assert controller.selected_folder == (folder if with_folder else None)
        window = MainWindow(controller, scan_runner=NoMediaRunner(),
                            operation_runner=NoMediaRunner(), **kwargs)
        qtbot.addWidget(window)
        windows.append(window)
        original = window.start_naming_startup
        window.start_naming_startup = lambda: original(binding_path=isolated / "binding.json", runner=runner)
        return window
    class Application:
        def __init__(self, arguments):
            assert arguments == ["music-renamer"]
        def setApplicationName(self, name):
            pass
        def exec(self):
            window = windows[0]
            controller = window.controller
            assert window.isVisible()
            assert controller.naming_readiness is NamingReadiness.PENDING
            if startup == "legacy":
                runner.deliver(MissingNamingBinding(isolated / "binding.json"))
            elif startup.startswith("shared"):
                runner.deliver(shared(isolated))
                if startup == "shared_ready":
                    runner.deliver(library(isolated))
            elif startup == "blocked":
                runner.deliver(code="invalid_document")
            expected = {"pending": NamingReadiness.PENDING, "legacy": NamingReadiness.LEGACY_READY,
                        "shared_pending": NamingReadiness.PENDING, "shared_ready": NamingReadiness.SHARED_READY,
                        "blocked": NamingReadiness.BLOCKED}[startup]
            assert controller.naming_readiness is expected
            assert controller.selected_folder == (folder if with_folder else None)
            assert window.folder_path_edit.text() == (str(folder) if with_folder else "")
            assert controller.busy_task is BusyTask.NONE
            assert controller.active_plan is None
            assert controller.latest_execution is None and controller.latest_undo is None
            assert not window.rename_button.isEnabled() and not window.undo_button.isEnabled()
            if expected in (NamingReadiness.PENDING, NamingReadiness.BLOCKED):
                assert not window.scan_button.isEnabled()
            if startup in ("pending", "shared_pending"):
                runner.deliver(code="cancelled")
            window.close()
            assert not window.isVisible()
            return 0
    monkeypatch.setattr(app, "QApplication", Application)
    monkeypatch.setattr(app, "MainWindow", make_window)
    cwd = Path.cwd()
    before = set(isolated.rglob("*"))
    assert app.main(["music-renamer", *(["--folder", str(folder)] if with_folder else [])]) == 0
    assert Path.cwd() == cwd
    assert set(isolated.rglob("*")) == before


@pytest.mark.skipif(os.name != "nt", reason="real cmd launcher / Windows Qt platform")
@pytest.mark.parametrize("entry,case", [('batch','none'),('powershell','none'),
    ('powershell','unicode'),('powershell','special'),('powershell','trailing'),
    ('powershell','double_trailing'),('powershell','root')])
def test_windows_launcher_and_native_gui(isolated, entry, case):
    root = Path(__file__).resolve().parents[1]
    bootstrap = isolated / "bootstrap"
    bootstrap.mkdir()
    bootstrap.joinpath("sitecustomize.py").write_bytes(
        Path(__file__).with_name("startup_folder_probe.py").read_bytes())
    result = isolated / "result.json"
    folder = (None if case == 'none' else Path(isolated.anchor) if case == 'root' else
              isolated / ("歌曲 & (demo) ! 100% ^ '單引號'" if case == 'special' else "中文 音樂"))
    if folder is not None and case != 'root':
        folder.mkdir()
    raw_folder = None if folder is None else str(folder) + ('\\' if case == 'trailing' else '\\\\' if case == 'double_trailing' else '')
    environment = dict(os.environ, QT_QPA_PLATFORM="windows", PYTHONDONTWRITEBYTECODE="1",
                       PYTHONPATH=str(bootstrap) + os.pathsep + str(root / "src"),
                       MUSIC_RENAMER_B1_RESULT=str(result),
                       MUSIC_RENAMER_B1_FOLDER="" if folder is None else str(folder))
    launcher = root / "啟動 Music Renamer.bat"
    command = f'"{launcher}"'
    # One cmd invocation, quoted path argument; never CALL/re-evaluate user text.
    invocation = f'"{os.environ["COMSPEC"]}" /d /v:off /s /c "{command}"'
    if entry == "powershell":
        def literal(value):
            return "'" + str(value).replace("'", "''") + "'"
        script = "$ErrorActionPreference='Stop'; try { & " + literal(root / '啟動 Music Renamer.ps1')
        if folder is not None:
            script += " -Folder " + literal(raw_folder)
        script += "; exit $LASTEXITCODE } catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }"
        invocation = [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                      "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]
    completed = subprocess.run(invocation, env=environment, cwd=isolated,
                               input="", capture_output=True, text=True, timeout=45)
    result.with_suffix(".process.json").write_text(json.dumps(dict(
        exit_code=completed.returncode, stdout=completed.stdout, stderr=completed.stderr
    ), ensure_ascii=False), encoding="utf-8")
    assert completed.returncode == 0, (completed.stdout, completed.stderr)
    evidence = json.loads(result.read_text(encoding="utf-8"))
    assert evidence["platform"] == "windows"
    assert evidence["folder"] == ("" if folder is None else str(folder))
    assert evidence['argv'] == ([] if folder is None else ['--folder',raw_folder])
    assert evidence["closed"] and evidence["no_operations"]
    assert result.with_suffix(".png").is_file()
    assert not list((isolated / "APPDATA").rglob("*"))

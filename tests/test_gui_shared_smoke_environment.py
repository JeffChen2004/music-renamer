"""Dev-only setup, native persistence and real Shared GUI with isolated paths."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest

from music_renamer_core.naming_library import TemplateDefinition
from music_renamer_core.naming_library_store import NamingLibraryStore
from music_renamer_gui.controller import ApplicationController, NamingReadiness
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.naming_binding import NamingBinding, NamingBindingStore, NamingMode
from music_renamer_gui.settings import ApplicationSettingsStore, default_settings_path

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("shared_gui_smoke", REPO / "dev/shared_gui_smoke.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def test_setup_roundtrip_and_no_overwrite(tmp_path, monkeypatch):
    official = tmp_path / "official"
    official.mkdir()
    sentinel = official / "settings.json"
    sentinel.write_bytes(b"production sentinel")
    monkeypatch.setenv("APPDATA", str(official))
    with smoke.isolated_appdata(tmp_path / "isolated 中文 空格") as root:
        binding, library = smoke.prepare_environment(root)
        assert binding.binding.mode is NamingMode.SHARED
        assert binding.binding.selected_template_id == smoke.SEED_ID
        assert binding.binding.library_path == str(library.token.path)
        assert ApplicationSettingsStore().load().extraction_rules.artist_quoted_title is False
        assert not default_settings_path().exists()  # Missing local settings use valid defaults.
        store = NamingLibraryStore()
        candidate = library.library.add_template(TemplateDefinition("custom.saved", "Saved", "{title}"))
        saved = store.save(candidate, library.token)
        paths = (saved.token.path, binding.token.path)
        before = tuple(path.read_bytes() for path in paths)
        again_binding, again_library = smoke.prepare_environment(root)
        assert again_library == saved and again_binding == binding
        assert before == tuple(path.read_bytes() for path in paths)
    assert os.environ["APPDATA"] == str(official) and sentinel.read_bytes() == b"production sentinel"


@pytest.mark.parametrize("broken", ["library", "binding", "settings", "missing_id", "wrong_path", "partial"])
def test_invalid_environment_stops_without_repair(tmp_path, monkeypatch, broken):
    root = tmp_path / "isolated"
    with smoke.isolated_appdata(root):
        binding, library = smoke.prepare_environment(root)
        if broken in ("library", "binding", "settings"):
            path = {"library": library.token.path, "binding": binding.token.path,
                    "settings": default_settings_path()}[broken]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"invalid JSON")
        elif broken == "partial":
            binding.token.path.unlink()
        else:
            candidate = NamingBinding(NamingMode.SHARED,
                str(tmp_path / "not-isolated.json") if broken == "wrong_path" else binding.binding.library_path,
                "custom.absent" if broken == "missing_id" else smoke.SEED_ID)
            NamingBindingStore().save(candidate, binding.token)
        before = {p: p.read_bytes() for p in root.rglob("*.json")}
    called = []
    monkeypatch.setattr(smoke, "launch_gui", lambda _: called.append(True))
    assert smoke.main(["--root", str(root)]) == 1
    assert not called and before == {p: p.read_bytes() for p in root.rglob("*.json")}


@pytest.mark.parametrize("location", ["same", "child", "parent", "relative"])
def test_reject_formal_appdata_roots(tmp_path, monkeypatch, location):
    official = tmp_path / "official"
    monkeypatch.setenv("APPDATA", str(official))
    root = {"same": official, "child": official / "child", "parent": tmp_path,
            "relative": Path("relative")}[location]
    with pytest.raises(ValueError):
        with smoke.isolated_appdata(root):
            pytest.fail("Unsafe environment admitted")
    assert os.environ["APPDATA"] == str(official)


def test_real_gui_manager_save_review_adopt_and_restart(qtbot, tmp_path):
    with smoke.isolated_appdata(tmp_path / "isolated 中文") as root:
        smoke.prepare_environment(root)
        window = MainWindow(ApplicationController())
        qtbot.addWidget(window)
        window.start_naming_startup()
        qtbot.waitUntil(lambda: window.controller.naming_readiness is NamingReadiness.SHARED_READY, timeout=15000)
        assert window.template_selector.isEnabled() and window.manager_button.isEnabled()
        window._manager_requested()
        dialog, manager = window.manager_dialog, window.manager_host
        dialog._ask = lambda _: True
        qtbot.waitUntil(lambda: manager.session.state.pending is None, timeout=15000)
        dialog.begin_add()
        dialog.name_edit.setText("Manual persistent template")
        dialog.template_edit.setText("{title} — {artist}")
        assert dialog.apply_form()
        selected_id = dialog._selected_id
        dialog.save()
        qtbot.waitUntil(lambda: window.naming_host.reviewed_library is not None, timeout=15000)
        assert window.controller.template_text == "【{artist}】 {title}"
        dialog.reject()
        window._confirm_adoption = lambda _: "adopt"
        window._adoption_requested()
        assert window.controller.naming_readiness is NamingReadiness.SHARED_READY
        window._template_selection_requested(window.template_selector.findData(selected_id))
        qtbot.waitUntil(lambda: window.controller.naming_readiness is NamingReadiness.SHARED_READY, timeout=15000)
        assert window.controller.template_text == "{title} — {artist}"
        assert window.close()
        # Setup runs again on restart without resetting Library or Binding.
        smoke.prepare_environment(root)
        restarted = MainWindow(ApplicationController())
        qtbot.addWidget(restarted)
        restarted.start_naming_startup()
        qtbot.waitUntil(lambda: restarted.controller.naming_readiness is NamingReadiness.SHARED_READY, timeout=15000)
        assert restarted.template_selector.currentData() == selected_id
        assert restarted.controller.template_text == "{title} — {artist}"
        assert restarted.close()


def test_launcher_from_external_directory(tmp_path):
    command = f'call "{REPO / "啟動 Music Renamer - Shared 測試.bat"}" --root "{tmp_path / "隔離 空格"}" --setup-only'
    result = subprocess.run("cmd.exe /d /c " + command,
                            cwd=tmp_path, capture_output=True, timeout=20, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    assert str(REPO / ".venv/Scripts/python.exe").lower() in result.stdout.replace("/", "\\").lower()


def test_launch_reuses_production_entry_and_restores_factory(qtbot, tmp_path, monkeypatch):
    from music_renamer_gui import app
    original = app.MainWindow
    invoked = []

    def entry(args):
        window = app.MainWindow(ApplicationController())
        qtbot.addWidget(window)
        assert "[Shared 測試環境]" in window.windowTitle()
        assert str(tmp_path) in window.windowTitle()
        invoked.append(args)
        assert window.close()
        return 7

    monkeypatch.setattr(app, "main", entry)
    assert smoke.launch_gui(tmp_path) == 7
    assert invoked == [["music-renamer-shared-smoke"]] and app.MainWindow is original


def test_setup_requires_explicit_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "official"))
    with pytest.raises(ValueError, match="explicit isolated"):
        smoke.prepare_environment(tmp_path / "test")
    assert not list(tmp_path.iterdir())


def test_linked_local_settings_rejected_without_reading_target(tmp_path):
    with smoke.isolated_appdata(tmp_path / "isolated") as root:
        smoke.prepare_environment(root)
        target = tmp_path / "outside-sentinel.json"
        target.write_bytes(b"do not read or overwrite")
        os.link(target, default_settings_path())
        with pytest.raises(ValueError, match="linked test path"):
            smoke.prepare_environment(root)
        assert target.read_bytes() == b"do not read or overwrite"


def test_actual_production_entry_shared_startup_subprocess(tmp_path):
    code = f'''
import importlib.util
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from music_renamer_gui import app
from music_renamer_gui.controller import NamingReadiness
spec = importlib.util.spec_from_file_location("dev_smoke", {str(REPO / "dev/shared_gui_smoke.py")!r})
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)
original = app.MainWindow
class ObservedWindow(original):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)
        self.timer.start(10)
        QTimer.singleShot(5000, lambda: QApplication.instance().exit(3))
    def check(self):
        if self.controller.naming_readiness is NamingReadiness.SHARED_READY:
            self.timer.stop()
            if not (self.template_selector.isEnabled() and self.manager_button.isEnabled()
                    and "[Shared 測試環境]" in self.windowTitle()):
                QApplication.instance().exit(2)
                return
            print("REAL ENTRY SHARED READY / SELECTOR / MANAGER / MARKED TITLE", flush=True)
            self.close()
app.MainWindow = ObservedWindow
raise SystemExit(smoke.main(["--root", {str(tmp_path / "真實 entry 空格")!r}]))
'''
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=tmp_path,
                            capture_output=True, timeout=20, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "REAL ENTRY SHARED READY" in result.stdout


@pytest.fixture
def root_policy_repo(tmp_path, monkeypatch):
    repository = tmp_path / "模擬 Repository 空格"
    repository.mkdir()
    repository = repository.resolve()
    monkeypatch.setattr(smoke, "REPOSITORY_ROOT", repository)
    monkeypatch.setattr(smoke, "DEFAULT_ROOT", repository / ".dev-shared-smoke")
    monkeypatch.setenv("APPDATA", str(tmp_path / "official-appdata"))
    return repository


@pytest.mark.parametrize("location", ["default", "child", "external", "repo_prefix_sibling", "case"])
def test_root_policy_allows_approved_locations(root_policy_repo, tmp_path, location):
    repository = root_policy_repo
    root = {
        "default": smoke.DEFAULT_ROOT,
        "child": smoke.DEFAULT_ROOT / "子目錄 空格",
        "external": tmp_path / "外部測試",
        "repo_prefix_sibling": repository.with_name(repository.name + "-other"),
        "case": Path(str(smoke.DEFAULT_ROOT).upper()),
    }[location]
    original_appdata = os.environ["APPDATA"]
    with smoke.isolated_appdata(root) as admitted:
        first = smoke.prepare_environment(admitted)
        before = tuple(result.token.path.read_bytes() for result in first)
        assert smoke.prepare_environment(admitted) == first
        assert before == tuple(result.token.path.read_bytes() for result in first)
        assert admitted.is_relative_to(smoke.DEFAULT_ROOT) if location in ("default", "child", "case") else not admitted.is_relative_to(repository)
    assert os.environ["APPDATA"] == original_appdata


@pytest.mark.parametrize("location", ["repository", "other", "sibling_prefix", "traversal", "traversal_external"])
def test_root_policy_rejects_before_setup_or_gui(root_policy_repo, tmp_path, monkeypatch, location):
    repository = root_policy_repo
    root = {
        "repository": repository,
        "other": repository / "other-shared-smoke",
        "sibling_prefix": repository / ".dev-shared-smoke-other",
        "traversal": smoke.DEFAULT_ROOT / ".." / "escape",
        "traversal_external": smoke.DEFAULT_ROOT / ".." / ".." / "outside",
    }[location]
    calls = []
    monkeypatch.setattr(smoke, "prepare_environment", lambda _: calls.append("setup"))
    monkeypatch.setattr(smoke, "launch_gui", lambda _: calls.append("gui"))
    original_appdata = os.environ["APPDATA"]
    before = set(tmp_path.rglob("*"))
    assert smoke.main(["--root", str(root)]) == 1
    assert not calls and set(tmp_path.rglob("*")) == before
    assert os.environ["APPDATA"] == original_appdata


@pytest.mark.parametrize("target", ["unignored", "official"])
def test_root_policy_rejects_junction_before_setup(root_policy_repo, tmp_path, monkeypatch, target):
    destination = root_policy_repo / "unignored" if target == "unignored" else Path(os.environ["APPDATA"])
    destination.mkdir()
    smoke.DEFAULT_ROOT.mkdir()
    junction = smoke.DEFAULT_ROOT / "looks-approved"
    command = f'cmd.exe /d /c mklink /J "{junction}" "{destination}"'
    result = subprocess.run(command, capture_output=True, timeout=10)
    if result.returncode != 0:
        pytest.skip(f"Junction creation unavailable, exit={result.returncode}: {result.stderr!r}")
    calls = []
    monkeypatch.setattr(smoke, "prepare_environment", lambda _: calls.append("setup"))
    monkeypatch.setattr(smoke, "launch_gui", lambda _: calls.append("gui"))
    before = set(destination.iterdir())
    assert smoke.main(["--root", str(junction)]) == 1
    assert not calls and set(destination.iterdir()) == before


def test_root_policy_direct_setup_cannot_bypass_admission(root_policy_repo, tmp_path, monkeypatch):
    root = root_policy_repo / "unignored"
    monkeypatch.setenv("APPDATA", str(root / "appdata"))
    calls = []
    monkeypatch.setattr(smoke, "ApplicationSettingsStore", lambda: calls.append("settings IO"))
    before = set(tmp_path.rglob("*"))
    with pytest.raises(ValueError, match="inside .dev-shared-smoke"):
        smoke.prepare_environment(root)
    assert not calls and set(tmp_path.rglob("*")) == before

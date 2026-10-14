"""Explicit dev-only setup and marked launch of the unchanged GUI entry point."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import sys

from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import (
    LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
    default_naming_library_path,
)
from music_renamer_gui.naming_binding import (
    LoadedNamingBinding, MissingNamingBinding, NamingBinding, NamingBindingStore,
    NamingMode, default_naming_binding_path,
)
from music_renamer_gui.settings import ApplicationSettingsStore, default_settings_path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPOSITORY_ROOT / ".dev-shared-smoke"
SEED_ID = "custom.shared-smoke"


def _reject_redirects(path: Path) -> None:
    # Dev settings are a trusted private directory, not an alias to user data.
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or stat.S_ISREG(info.st_mode) and info.st_nlink > 1):
            raise ValueError(f"Redirected/linked test path is not allowed: {entry}")


def _validated_root(root: Path) -> Path:
    if not root.is_absolute():
        raise ValueError("Test root must be absolute")
    if ".." in root.parts:
        raise ValueError("Test root must not contain '..' traversal")
    _reject_redirects(root)
    root = root.resolve()
    if root.is_relative_to(REPOSITORY_ROOT) and not root.is_relative_to(DEFAULT_ROOT):
        raise ValueError("Repository test roots must be inside .dev-shared-smoke")
    return root


@contextmanager
def isolated_appdata(root: Path):
    root = _validated_root(root)
    previous = os.environ.get("APPDATA")
    if previous:
        official = Path(previous).resolve()
        if root == official or root in official.parents or official in root.parents:
            raise ValueError("Test root must be separate from the original APPDATA")
    os.environ["APPDATA"] = str(root / "appdata")
    try:
        yield root
    finally:
        if previous is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = previous


def prepare_environment(root: Path) -> tuple[LoadedNamingBinding, LoadedNamingLibrary]:
    """Caller must enter isolated_appdata first. No legacy import or repair."""
    root = _validated_root(root)
    if not root.is_absolute() or os.path.normcase(os.environ.get("APPDATA", "")) != os.path.normcase(str(root / "appdata")):
        raise ValueError("Setup requires the explicit isolated APPDATA context")
    library_path = default_naming_library_path()
    binding_path = default_naming_binding_path()
    settings_path = default_settings_path()
    for path in (library_path, binding_path, settings_path):
        _reject_redirects(path)
    # Strict local load before any initialization; do not use startup fallback.
    ApplicationSettingsStore().load()
    libraries, bindings = NamingLibraryStore(), NamingBindingStore()
    library, binding = libraries.load(), bindings.load()
    if isinstance(library, MissingNamingLibrary) and isinstance(binding, MissingNamingBinding):
        library = libraries.initialize(NamingLibrary(templates=(
            TemplateDefinition(SEED_ID, "Shared 測試・括號格式", "【{artist}】 {title}"),
        )))
        binding = bindings.save(NamingBinding(NamingMode.SHARED, str(library.token.path), SEED_ID), binding)
    elif not isinstance(library, LoadedNamingLibrary) or not isinstance(binding, LoadedNamingBinding):
        raise ValueError("Incomplete test data; no automatic repair/reset. See docs/shared-gui-smoke.md")
    if (binding.binding.mode is not NamingMode.SHARED
            or os.path.normcase(binding.binding.library_path) != os.path.normcase(str(library.token.path))):
        raise ValueError("Test Binding must reference this isolated Shared Library")
    library.library.resolve_template(binding.binding.selected_template_id)
    return binding, library


def launch_gui(root: Path) -> int:
    """Reuse production main/startup; only decorate the dev process Window title."""
    from music_renamer_gui import app as gui_app

    original = gui_app.MainWindow

    class SharedSmokeWindow(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.setWindowTitle(f"[Shared 測試環境] {self.windowTitle()} — {root}")

    # This process-local entry-point factory changes no production file or API.
    gui_app.MainWindow = SharedSmokeWindow
    try:
        return gui_app.main(["music-renamer-shared-smoke"])
    finally:
        gui_app.MainWindow = original


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--setup-only", action="store_true", help="Validate/setup without opening GUI")
    args = parser.parse_args(argv)
    try:
        with isolated_appdata(args.root) as root:
            binding, library = prepare_environment(root)
            print(f"Shared DEVELOPMENT environment: {root}", flush=True)
            print(f"Python: {sys.executable}\nAPPDATA: {os.environ['APPDATA']}", flush=True)
            print(f"Binding: {binding.token.path}\nLibrary: {library.token.path}", flush=True)
            print("No audio samples are created. Do not use real audio directories or Rename/Undo.", flush=True)
            return 0 if args.setup_only else launch_gui(root)
    except Exception as error:
        print(f"Shared test startup STOPPED: {getattr(error, 'code', type(error).__name__)}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Opt-in, read-only path diagnostics for this internal packaging POC.

No QApplication, Store operation, argument rewriting, close timer, or GUI hook.
Without the explicit environment opt-in this hook performs no application IO.
"""
import os

if os.environ.get("MUSIC_RENAMER_POC_EVIDENCE"):
    import json
    import sys
    from pathlib import Path
    from importlib import metadata

    destination = Path(os.environ["MUSIC_RENAMER_POC_EVIDENCE"])
    if not destination.is_absolute() or not destination.is_dir():
        raise RuntimeError("POC evidence must be an existing absolute directory")
    # Prevent accidental diagnostics against the real user profile.
    for key, name in (("APPDATA", "AppData"), ("LOCALAPPDATA", "LocalAppData"),
                      ("TEMP", "Temp"), ("TMP", "Temp")):
        if Path(os.environ.get(key, "")).resolve() != destination / name:
            raise RuntimeError(f"POC isolation mismatch: {key}")
    import music_renamer_core
    import music_renamer_gui
    from music_renamer_core.naming_library_store import default_naming_library_path
    from music_renamer_gui.settings import default_settings_path
    from music_renamer_gui.catalog import default_catalog_path
    from PySide6.QtCore import qVersion, QLibraryInfo

    values = dict(
        pid=os.getpid(), executable=sys.executable, frozen=bool(getattr(sys, "frozen", False)),
        argv=sys.argv,
        bundle_root=str(getattr(sys, "_MEIPASS", "")), python=sys.version.split()[0],
        package_version=metadata.version("music-renamer-core"), qt=qVersion(),
        core=music_renamer_core.__file__, gui=music_renamer_gui.__file__,
        catalog=str(default_catalog_path()), settings=str(default_settings_path()),
        shared_default=str(default_naming_library_path()),
        qt_plugins=QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath),
        sys_path=sys.path,
    )
    # Exclusive output: evidence from a previous process is never replaced.
    with (destination / "runtime-paths.json").open("x", encoding="utf-8") as stream:
        json.dump(values, stream, ensure_ascii=False, indent=2)

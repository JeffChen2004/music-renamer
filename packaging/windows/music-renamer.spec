from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata

root = Path(SPECPATH)
a = Analysis(
    [str(root / "entry.py")],
    pathex=[], binaries=[], datas=copy_metadata("music-renamer-core"),
    hiddenimports=[], hookspath=[],
    runtime_hooks=[str(root / "runtime_diagnostics.py")],
    excludes=["pytest", "PyQt5", "PyQt6", "PySide2"],
    noarchive=False,
)
# The installation wheel URL is build provenance, not runtime application data.
# Keep it in evidence, not in the distributed metadata.
a.datas = [item for item in a.datas if Path(item[0]).name != "direct_url.json"]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [("X utf8", None, "OPTION")],
    exclude_binaries=True, name="MusicRenamer", debug=False,
    bootloader_ignore_signals=False, strip=False, upx=False, console=True,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="MusicRenamer")

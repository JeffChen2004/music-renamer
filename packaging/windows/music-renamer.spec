from pathlib import Path
import json
import os
import runpy
from PyInstaller.utils.hooks import copy_metadata

root = Path(SPECPATH)
policy = runpy.run_path(str(root / "bundle_policy.py"))
audit = Path(os.environ["MUSIC_RENAMER_BUILD_EVIDENCE"])
if not audit.is_absolute() or not audit.is_dir():
    raise RuntimeError("Use build_poc.py with a fresh isolated output directory")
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
# setuptools now includes the owned project's LICENSE inside dist-info. This
# internal runtime layout retains the reviewed six metadata files. Preserve the
# license in build evidence; R2 must assemble public distribution license texts.
license_destination = "music_renamer_core-0.5.0.dist-info/licenses/LICENSE"
metadata_licenses = [item for item in a.datas if item[0].replace("\\", "/") == license_destination]
for item in metadata_licenses:
    import shutil
    shutil.copyfile(item[1], audit / "project-LICENSE.txt")
a.datas = [item for item in a.datas if item not in metadata_licenses]
a.binaries, removed = policy["filter_binaries"](a.binaries)
with (audit / "exclusions.json").open("x", encoding="utf-8") as stream:
    json.dump(dict(status="PASS", configuration="internal-158-v1", count=len(removed),
                   removed=removed, metadata_license_in_evidence=bool(metadata_licenses)), stream, indent=2)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [("X utf8", None, "OPTION")],
    exclude_binaries=True, name="MusicRenamer", debug=False,
    bootloader_ignore_signals=False, strip=False, upx=False, console=True,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="MusicRenamer")

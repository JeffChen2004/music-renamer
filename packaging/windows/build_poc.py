"""Build an internal onedir from an archived HEAD and a non-editable wheel."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tomllib

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BUILD_EVIDENCE = None


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    global BUILD_EVIDENCE
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    output = args.output_root
    if not output.is_absolute():
        raise RuntimeError("Output root must be absolute")
    output = output.resolve()
    if output == REPO or REPO in output.parents:
        raise RuntimeError("Output must be outside the repository")
    for node in (output, *output.parents):
        if node.exists() and node.lstat().st_file_attributes & 0x400:
            raise RuntimeError(f"Refusing reparse point: {node}")
    if sys.prefix == sys.base_prefix or REPO in Path(sys.prefix).resolve().parents:
        raise RuntimeError("Use a dedicated external build venv")
    if sys.version_info[:3] != (3, 12, 14) or platform.machine() != "AMD64":
        raise RuntimeError("Expected Windows AMD64 Python 3.12.14")
    if os.name != "nt":
        raise RuntimeError("Windows required")
    output.mkdir(parents=True, exist_ok=True)
    evidence = output / "evidence"
    evidence.mkdir(exist_ok=True)
    for name in ("source-export", "wheelhouse", "dist", "pyinstaller-work"):
        if (output / name).exists():
            raise RuntimeError(f"Refusing to overwrite existing {name}")
    BUILD_EVIDENCE = evidence
    env = os.environ.copy()
    for key, name in (("TEMP", "temp"), ("TMP", "temp"),
                      ("APPDATA", "build-appdata"), ("LOCALAPPDATA", "build-localappdata")):
        path = output / name
        path.mkdir(exist_ok=True)
        env[key] = str(path)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYINSTALLER_CONFIG_DIR"] = str(output / "pyinstaller-cache")
    # Do not let unrelated native tools (e.g. Poppler ICU) supply same-named
    # DLLs to PyInstaller's dependency resolver. This changes child env only.
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("Git executable unavailable")
    env["PATH"] = os.pathsep.join([str(Path(sys.prefix) / "Scripts"), sys.base_prefix,
                                  str(Path(os.environ["SystemRoot"]) / "System32"),
                                  os.environ["SystemRoot"]])
    write(evidence / "build-environment.json", dict(path=env["PATH"], git=git,
        temp=env["TEMP"], appdata=env["APPDATA"], localappdata=env["LOCALAPPDATA"]))
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
        env.pop(key, None)
    commands = []

    def run(command, label, cwd=output):
        commands.append(dict(command=[str(x) for x in command], cwd=str(cwd)))
        write(evidence / "commands.json", commands)
        with (evidence / (label + ".log")).open("w", encoding="utf-8") as stream:
            result = subprocess.run(command, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError(f"{label} failed ({result.returncode}); see evidence")

    head = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    if subprocess.check_output(["git", "-C", str(REPO), "diff", "--name-only"], text=True).strip():
        raise RuntimeError("Tracked source differs from HEAD")
    if subprocess.check_output(["git", "-C", str(REPO), "diff", "--cached", "--name-only"], text=True).strip():
        raise RuntimeError("Staging must be empty")
    # This archive prevents build backends from writing into the real checkout.
    archive = output / "source.tar"
    run([git, "-C", str(REPO), "archive", "--format=tar", "--output", str(archive), head], "source-archive")
    export = output / "source-export"
    with tarfile.open(archive) as stream:
        stream.extractall(export, filter="data")
    source_version = tomllib.loads((export / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    python = str(Path(sys.executable))
    run([python, "-I", "-B", "-m", "build", "--wheel", "--no-isolation", "--outdir", str(output / "wheelhouse"), str(export)], "wheel-build")
    wheels = list((output / "wheelhouse").glob("*.whl"))
    if len(wheels) != 1:
        raise RuntimeError("Expected exactly one project wheel")
    run([python, "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check", "--require-virtualenv",
         "install", "--no-index", "--no-deps", "--force-reinstall", str(wheels[0])], "project-install")
    verification = '''import json,sys,site; from pathlib import Path; from importlib import metadata
import music_renamer_core, music_renamer_gui
from PySide6.QtCore import qVersion
prefix=Path(sys.prefix).resolve()
origins=[Path(music_renamer_core.__file__).resolve(),Path(music_renamer_gui.__file__).resolve()]
assert all(prefix in path.parents for path in origins),origins
assert site.ENABLE_USER_SITE is False and sys.flags.isolated
assert metadata.version("music-renamer-core")==sys.argv[1]
assert qVersion()=="6.11.2"
dist=metadata.distribution("music-renamer-core")
direct=json.loads(dist.read_text("direct_url.json"))
assert not direct.get("dir_info",{}).get("editable",False)
print(json.dumps(dict(version=metadata.version("music-renamer-core"),prefix=str(prefix),origins=[str(p) for p in origins],qt=qVersion(),direct_url=direct),ensure_ascii=False))
'''
    run([python, "-I", "-B", "-X", "utf8", "-c", verification, source_version], "installed-verification")
    run([python, "-I", "-B", "-m", "pip", "check"], "pip-check")
    for file in HERE.glob("*.py"):
        ast.parse(file.read_text(encoding="utf-8"), filename=str(file))
    ast.parse((HERE / "music-renamer.spec").read_text(encoding="utf-8"))
    run([python, "-I", "-B", "-m", "PyInstaller", "--noconfirm", "--distpath", str(output / "dist"),
         "--workpath", str(output / "pyinstaller-work"), str(HERE / "music-renamer.spec")], "pyinstaller")
    bundle = output / "dist/MusicRenamer"
    files = []
    for path in sorted(bundle.rglob("*")):
        if path.is_file():
            relative = path.relative_to(bundle)
            if (set(relative.parts) & {".venv", "test_samples", "tests"} or path.suffix.lower() in {".dmp", ".opus", ".m4a"}
                    or path.name in {"settings.json", "naming-settings.json", "music-renamer.json"}):
                raise RuntimeError(f"Unexpected bundle data: {relative}")
            files.append(dict(path=str(relative), bytes=path.stat().st_size,
                              sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    for required in ("MusicRenamer.exe", "_internal/python312.dll", "_internal/PySide6/Qt6Core.dll",
                     "_internal/PySide6/Qt6Gui.dll", "_internal/PySide6/Qt6Widgets.dll",
                     "_internal/PySide6/plugins/platforms/qwindows.dll"):
        if not (bundle / required).is_file():
            raise RuntimeError(f"Missing runtime: {required}")
    from importlib import metadata
    versions = {dist.metadata["Name"]: dist.version for dist in metadata.distributions()}
    write(evidence / "bundle-manifest.json", files)
    write(evidence / "build-result.json", dict(status="PASS", head=head, version=source_version,
        python=sys.version, build_prefix=sys.prefix, versions=versions,
        packaging_files={str(p.relative_to(REPO)): hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in HERE.iterdir() if p.is_file()},
        wheel_sha256=hashlib.sha256(wheels[0].read_bytes()).hexdigest(),
        exe_sha256=hashlib.sha256((bundle / "MusicRenamer.exe").read_bytes()).hexdigest(),
        file_count=len(files), bytes=sum(item["bytes"] for item in files),
        qt_plugins=[item["path"] for item in files if "plugins" in Path(item["path"]).parts],
        warnings=[str(p) for p in (output / "pyinstaller-work").rglob("warn-*.txt")],
        reproducibility="NOT_VERIFIED: one build only", clean_windows="NOT_VERIFIED"))
    print(f"One-folder built: {bundle}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if BUILD_EVIDENCE is not None:
            write(BUILD_EVIDENCE / "build-failure.json", dict(status="FAIL", error=str(error)))
        print(f"BUILD FAILED: {error}", file=sys.stderr)
        raise SystemExit(1)

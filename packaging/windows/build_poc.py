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
import tempfile
import tomllib
import runpy

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
POLICY = runpy.run_path(str(HERE / "bundle_policy.py"))
BUILD_EVIDENCE = None


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def publish_pass(path, value):
    """The final commit point: no partial success JSON at the public path."""
    if path.exists():
        raise RuntimeError("Refusing to replace an existing build result")
    descriptor, name = tempfile.mkstemp(prefix=".build-result-", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        # Cleanup must not replace the original write/rename error.
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def main():
    global BUILD_EVIDENCE
    # A rejected second invocation must not write into a previous run's evidence.
    BUILD_EVIDENCE = None
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    output = POLICY["fresh_output"](args.output_root, REPO, sys.prefix)
    if sys.prefix == sys.base_prefix or REPO in Path(sys.prefix).resolve().parents:
        raise RuntimeError("Use a dedicated external build venv")
    if sys.version_info[:3] != (3, 12, 14) or platform.machine() != "AMD64":
        raise RuntimeError("Expected Windows AMD64 Python 3.12.14")
    if os.name != "nt":
        raise RuntimeError("Windows required")
    from importlib import metadata
    pins = {}
    for line in (HERE / "requirements-build.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, version = line.split("==")
            if metadata.version(name) != version:
                raise RuntimeError(f"Build dependency mismatch: {name}")
            pins[name] = version
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("Git executable unavailable")
    def git_output(*arguments):
        return subprocess.check_output([git, "--no-optional-locks", "-C", str(REPO), *arguments],
                                       text=True, encoding="utf-8").strip()
    head = git_output("rev-parse", "HEAD")
    changed = git_output("diff", "--name-only", "-z").split("\0")
    untracked = git_output("ls-files", "--others", "--exclude-standard", "-z").split("\0")
    POLICY["check_changes"]([p for p in changed if p], [p for p in untracked if p],
                            git_output("diff", "--cached", "--name-only"))
    output.mkdir(parents=True)
    evidence = output / "evidence"
    evidence.mkdir(exist_ok=True)
    for name in ("source-export", "wheelhouse", "dist", "pyinstaller-work"):
        if (output / name).exists():
            raise RuntimeError(f"Refusing to overwrite existing {name}")
    BUILD_EVIDENCE = evidence
    snapshot = output / "packaging-snapshot"
    packaging_inputs = {}
    for relative in POLICY["PACKAGING_INPUTS"]:
        source = REPO / relative
        if source.is_file():
            destination = snapshot / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            packaging_inputs[relative] = POLICY["sha"](destination)
    active = snapshot / "packaging/windows"
    write(evidence / "build-provenance.json", dict(status="STARTED", application_source_head=head,
        packaging_base_head=head, packaging_dirty=bool(any(changed) or any(untracked)),
        packaging_snapshot_sha256=packaging_inputs, pins=pins,
        python=sys.version, build_prefix=sys.prefix, output_root=str(output),
        runtime_configuration="internal-158-v1", functional_acceptance="NOT_VERIFIED"))
    env = os.environ.copy()
    for key, name in (("TEMP", "temp"), ("TMP", "temp"),
                      ("APPDATA", "build-appdata"), ("LOCALAPPDATA", "build-localappdata")):
        path = output / name
        path.mkdir(exist_ok=True)
        env[key] = str(path)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYINSTALLER_CONFIG_DIR"] = str(output / "pyinstaller-cache")
    env["MUSIC_RENAMER_BUILD_EVIDENCE"] = str(evidence)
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
    for file in active.glob("*.py"):
        ast.parse(file.read_text(encoding="utf-8"), filename=str(file))
    ast.parse((active / "music-renamer.spec").read_text(encoding="utf-8"))
    run([python, "-I", "-B", "-m", "PyInstaller", "--noconfirm", "--distpath", str(output / "dist"),
         "--workpath", str(output / "pyinstaller-work"), str(active / "music-renamer.spec")], "pyinstaller")
    bundle = output / "dist/MusicRenamer"
    files = POLICY["manifest"](bundle)
    write(evidence / "bundle-manifest.json", files)
    for item in files:
        relative = Path(item["path"])
        path = bundle / relative
        if (set(relative.parts) & {".venv", "test_samples", "tests"} or path.suffix.lower() in {".dmp", ".opus", ".m4a"}
                or path.name in {"settings.json", "naming-settings.json", "music-renamer.json"}):
            raise RuntimeError(f"Unexpected bundle data: {relative}")
    for required in ("MusicRenamer.exe", "_internal/python312.dll", "_internal/PySide6/Qt6Core.dll",
                     "_internal/PySide6/Qt6Gui.dll", "_internal/PySide6/Qt6Widgets.dll",
                     "_internal/PySide6/plugins/platforms/qwindows.dll"):
        if not (bundle / required).is_file():
            raise RuntimeError(f"Missing runtime: {required}")
    reference = json.loads((active / "payload-reference.json").read_text(encoding="utf-8"))["files"]
    comparison = POLICY["compare_payload"](bundle, files, reference)
    write(evidence / "reference-comparison.json", comparison)
    if any(item["status"] == "REVIEW_REQUIRED" for item in comparison):
        raise RuntimeError("Unexplained retained-file drift; see reference-comparison.json; stop for review")
    exclusions = json.loads((evidence / "exclusions.json").read_text(encoding="utf-8"))
    if exclusions["count"] != 13:
        raise RuntimeError("Incorrect exclusion audit")
    versions = {dist.metadata["Name"]: dist.version for dist in metadata.distributions()}
    write(evidence / "bundle-manifest.json", files)
    result = dict(status="PASS", head=head, version=source_version,
        python=sys.version, build_prefix=sys.prefix, versions=versions,
        packaging_files=packaging_inputs,
        wheel_sha256=hashlib.sha256(wheels[0].read_bytes()).hexdigest(),
        exe_sha256=hashlib.sha256((bundle / "MusicRenamer.exe").read_bytes()).hexdigest(),
        file_count=len(files), bytes=sum(item["bytes"] for item in files),
        qt_plugins=[item["path"] for item in files if "plugins" in Path(item["path"]).parts],
        warnings=[str(p) for p in (output / "pyinstaller-work").rglob("warn-*.txt")],
        reproducibility="NOT_VERIFIED: one build only", clean_windows="NOT_VERIFIED",
        functional_acceptance="NOT_VERIFIED", runtime_configuration="internal-158-v1",
        exclusions=exclusions, comparison=comparison)
    provenance = json.loads((evidence / "build-provenance.json").read_text(encoding="utf-8"))
    provenance.update(status="BUILD_PASS", functional_acceptance="NOT_VERIFIED",
                      source_archive_sha256=POLICY["sha"](archive),
                      wheel_sha256=POLICY["sha"](wheels[0]), qt="6.11.2",
                      versions=versions, manifest_sha256=POLICY["sha"](evidence / "bundle-manifest.json"))
    write(evidence / "build-provenance.json", provenance)
    if json.loads((evidence / "build-provenance.json").read_text(encoding="utf-8")) != provenance:
        raise RuntimeError("Final provenance readback mismatch")
    if POLICY["sha"](evidence / "bundle-manifest.json") != provenance["manifest_sha256"]:
        raise RuntimeError("Final manifest readback mismatch")
    # Flush progress before committing: console failure must not leave PASS.
    print(f"One-folder verified; publishing final result: {bundle}", flush=True)
    publish_pass(evidence / "build-result.json", result)


def cli():
    try:
        main()
    except Exception as error:
        if BUILD_EVIDENCE is not None:
            try:
                write(BUILD_EVIDENCE / "build-failure.json", dict(status="FAIL", error=str(error)))
            except OSError as diagnostic_error:
                print(f"Could not save failure diagnostics: {diagnostic_error}", file=sys.stderr)
        print(f"BUILD FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())

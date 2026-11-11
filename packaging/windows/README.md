# Packaging Slice 1 — internal Windows onedir POC

Not a Release or Installer. Native Qt/IME stack overflow remains **Unresolved**.
No One-file, UPX, Qt upgrade, user-data migration, or business-logic changes.

## Previously verified POC results

- One-folder POC Build: **PASS**.
- Frozen smoke: **8/8 PASS** (five invalid-argument cases and three native GUI cases).
- Clean Windows / no Python / no checkout: **NOT_VERIFIED**.
- Qt/IME Native Stack Overflow: **Unresolved**.
- Release status: **Internal Development POC**, not a formal Release.

These results come from the previously completed POC verification, not a new run
for this README update. The 8/8 PASS covers only the frozen smoke scope described
below; it does not establish Frozen Functional Acceptance, complete Windows GUI
stability, or readiness for Public Stable Release sign-off.

## Environment

Use Windows AMD64 CPython **3.12.14** and a new absolute directory outside this
checkout and outside existing manual acceptance/IME evidence. Never install into
the development `.venv`, global Python, or user site-packages.

Prepare the external venv using an explicit Python executable. Set TEMP/TMP to
an existing directory under that new output root before `venv`/`ensurepip`.
This avoids falling back to a restricted or production temp directory.
Install `requirements-build.txt` into that venv, from official PyPI, using
`--require-virtualenv`; keep pip cache and install logs under the output root.
The file pins the complete resolved POC environment, including pip/backend/hooks.
The project wheel itself is built and installed separately, non-editable.

The supported build command (substitute actual absolute paths) is:

```text
<external-venv>\Scripts\python.exe -I -B -X utf8 <checkout>\packaging\windows\build_poc.py --output-root <new-output-root>
```

`scripts/build-windows.ps1 -BuildPython <external-python> -OutputRoot <root>` is
a thin alternative when local policy permits scripts. It does not change or
bypass Execution Policy. No system PATH/Registry modifications are required.

## Source / build contract

- Tracked source and staging must be unchanged; packaging-only new files can be
  untracked. The builder archives **HEAD**, rather than building in the checkout.
- Build backend writes only in the external source export. One wheel is installed
  with `--no-deps --no-index`; runtime dependencies were installed from the pins.
- Before freezing, isolated Python verifies metadata equals Source, both project
  packages reside in that venv, user site is disabled, install is non-editable and
  Qt is exactly 6.11.2. `pip check` must pass.
- The spec uses that installed package, not a `src` pathex. `entry.py` only calls
  the existing `app.main()`. Console is enabled, UTF-8 is selected, UPX disabled.
- Build subprocess PATH is restricted to the build Python, its base Python and
  Windows directories. Git is resolved explicitly before this restriction.
  Otherwise an unrelated tool's same-named ICU DLL can be incorrectly bundled.
- PyInstaller's standard PySide6 hooks collect runtime dependencies/plugins.
  Project distribution metadata is included; the build-local wheel URL is omitted
  from the bundle. No blanket inclusion of checkout files/user settings.
- `evidence/commands.json`, install/build logs, verification, build-result and
  bundle-manifest preserve HEAD, versions, warnings locations, file hashes, size
  and EXE SHA-256. Packaging files may be uncommitted: their hashes are recorded.
- Existing source-export/wheelhouse/dist/work directories are never erased or
  overwritten. Use a fresh output root for another build. There is no claim of
  byte-for-byte reproducibility from a single successful build.

## Frozen smoke (non-IME only)

Run with the same external build Python:

```text
<external-venv>\Scripts\python.exe -I -B -X utf8 <checkout>\packaging\windows\smoke_poc.py --bundle <output-root>\dist\MusicRenamer --output <new-absolute-smoke-directory>
```

This launches the real EXE with no GUI replacement or event/focus monkeypatches.
Five invalid argument cases must exit 2. Three bounded GUI cases cover no args,
a Chinese/spaced/trailing-backslash folder and synthetic existing config, and
diagnostics disabled. Each uses a different CWD and dedicated empty folder.
APPDATA/LOCALAPPDATA/TEMP/TMP are child-only; PATH contains Windows directories
only. Win32 enumeration observes a visible native Qt main window, verifies loaded
Python/Qt/qwindows DLLs come from the bundle, then requests normal WM_CLOSE.
Exit 0 is required. A hang or abnormal exit stops the matrix immediately; only
owned test processes are cleaned up, without retry or crash reproduction.

The optional `MUSIC_RENAMER_POC_EVIDENCE` runtime hook writes one exclusive JSON
report only when all four environment paths match the explicitly selected test
directory. It calls the real default-path functions inside the frozen interpreter;
it does not call Store load/initialize/save or change GUI behavior/arguments.
Without this opt-in there is no diagnostic file or application import from the
custom hook. This is internal POC instrumentation, not a new public CLI/API.

Catalog stays `%APPDATA%\Music Renamer\naming-settings.json`; GUI/Extraction
settings stay `%APPDATA%\Music Renamer\settings.json`; the underlying Shared
Store default stays `%APPDATA%\Music Naming\naming-settings.json`.
The formal GUI continues explicitly choosing the Renamer Catalog. The smoke
checks path lookup and unchanged synthetic data, not shared-tool integration or
full Store write acceptance. Existing user settings are never copied.

Build/evidence/venv stay outside Git. Existing `build/` and `dist/` ignore rules
are retained; do not add generated files, media, dumps or logs to the repository.

## Clean Windows validation

Development-machine smoke with a sanitized PATH is **not** clean Windows proof.
If no already-enabled Sandbox/clean VM is available, record NOT_VERIFIED. Do not
enable Windows features, install a VM, or change policy for this slice.

For later authorized validation: copy only the complete bundle into an existing
clean Windows AMD64 environment; verify no Python/checkout/venv/tool PATH is
present, set a new isolated profile/temp, launch with an empty folder, observe
the native window and close normally. Preserve logs/exit, and verify data paths.
Do not use real media or IME. Public Stable release, GUI/IME stability, high DPI,
accessibility, Rename/Undo, updates and Installer acceptance are outside Slice 1.

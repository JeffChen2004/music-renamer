# Windows one-folder — internal R1 158-file configuration

Not a Release or Installer. Native Qt/IME stack overflow remains **Unresolved**.
No One-file, UPX, Qt upgrade, user-data migration, or business-logic changes.

## R1 configuration and fail-closed build

The current build targets the reviewed **158-file runtime layout**. It is an
internal candidate, not a public Portable ZIP. The 171-file smoke results below
are historical evidence; a new build must obtain its own smoke results.

`bundle_policy.py` contains the exact 13 destination-path exclusions: ten
app-local VC++ Runtime copies, `PySide6/opengl32sw.dll`,
`PySide6/plugins/imageformats/qpdf.dll` and `PySide6/Qt6Pdf.dll` (under `_internal`
in the final bundle). No other Qt/Quick/QML/Virtual Keyboard/codec is pruned.
Missing, relocated, duplicate or differently cased exclusion paths stop the
build before the filtered TOC is returned. The final file set must match all
158 paths in `payload-reference.json`; an excluded basename anywhere also fails.

The reference contains reviewed historical hashes, PE image fingerprints and
stdlib ZIP member hashes, not bundled third-party binaries. Retained DLL/PYD
changes are accepted only when every byte except the PE checksum and terminal
certificate table matches; this is not signature validation. ZIP container
changes require identical member names/content hashes. A newly assembled EXE
and the owned package's metadata are recorded as new build outputs. Other drift
stops for review. Historical DLLs are never copied back to hide drift.

The fixed six-file package metadata layout excludes `direct_url.json` and the
owned package's generated `dist-info/licenses/LICENSE` attachment. When present,
that license is preserved as `evidence/project-LICENSE.txt`, also available in
the archived source. This is an **internal runtime layout**, not a compliant
public distribution: R2 must assemble the actual license/notices/Source payload.
No third-party license text is removed by this metadata rule.

Use a **nonexistent absolute output root** outside both checkout and build venv.
All pinned requirements are checked before installation/build. Only the listed
Packaging inputs and `tests/test_windows_packaging.py` may be dirty/untracked;
staging and application source must be unchanged. HEAD is archived for the
application wheel; current Packaging files are copied into an external snapshot
and individually hashed. No development `.venv` or editable install is used.

`evidence/exclusions.json`, `bundle-manifest.json`, `reference-comparison.json`
and `build-provenance.json` preserve exact paths, hashes, build/source identity,
Python, PySide6/Qt, Mutagen, PyInstaller and hooks versions. `BUILD_PASS` means
construction/identity checks only; functional acceptance stays `NOT_VERIFIED`
until this new payload is actually tested. Failures preserve logs and never
overwrite an existing output root. Even a successful single build does not prove
byte-for-byte reproducibility.

Focused policy checks (using the prepared external build Python):

```text
<external-venv>\Scripts\python.exe -I -B <checkout>\tests\test_windows_packaging.py -v
```

## External VC++ Runtime prerequisite

This configuration does not distribute the ten Microsoft DLL copies. A matching
Microsoft Visual C++ x64 Runtime must already be available externally. The
supported-host startup smoke is not proof of clean Windows or missing-Runtime
behavior. Obtain prerequisites only from Microsoft's official page:
https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist

Do not download individual DLLs from unofficial sites. This build does not
download/install a Runtime, change Windows or bundle its installer. Clean
Windows / external Runtime installation recovery remain **NOT_VERIFIED**.
Third-party licensing and Corresponding Source remain incomplete; no public
ZIP/Installer/Release is authorized. Qt/IME stack overflow stays **Unresolved**.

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

- Application source and staging must be unchanged; only the explicit R1
  Packaging/test allowlist can differ. The builder archives **HEAD** for the
  application and snapshots current Packaging, rather than building in checkout.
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

## R2A — final-payload distribution documents (not an assembled Release)

The R1 policy is committed at `11436a316cb95952734cd9c24f8e66037bf07a18`.
The existing November 23 `build-01` artifact was built from application HEAD
`2a7f19f254c11776259f0d93f0974960c5a5126a` plus the recorded uncommitted
Packaging snapshot; it was not rebuilt from that later R1/P2 Commit. Its EXE
SHA-256 is `896ea7e6ab3ccc73da27087060b4caf0ca2a6dc0e6d77dfec9ffe952c964ff7c`.
The historical payload reference has different hashes and must not be relabeled
as the actual new-build manifest.

- [Actual retained-runtime notices](../../THIRD-PARTY-NOTICES.md)
- [Verified text subset, exact sources/hashes and pending coverage](../../LICENSES/third-party/INDEX.md)
- [Artifact/source/build-material mapping](../../docs/source-distribution.md#b1-r1-artifact-binding)
- [Binary versus owned-Source release blockers](../../docs/source-distribution.md#release-blocking-checklist)

The intended portable directory adds README.txt, the owned project LICENSE,
THIRD-PARTY-NOTICES.md, applicable LICENSES texts and build-info.json to the
complete runtime. Include the linked Source documentation (or a verified
accessible equivalent); do not ship broken relative links. The runtime count
remains a separate 158-file policy; release documentation increases the total
file count and needs its own complete manifest. No ZIP/template placeholder is
created by this documentation task.

Required notices/Source still missing, unresolved legal applicability, unknown
Source download location or incomplete build-info must block public binary
assembly/sign-off; an empty file or PENDING placeholder is not completion.
Exact layout and required fields are in the Source distribution contract.
Do not put APPDATA, media, build venvs, raw local logs/dumps or private machine
paths in the public payload. Internal provenance must be reviewed before any
public build-info is derived from it.

R2A only reuses existing inventory/TOCs and adds verified license documents.
It does not modify runtime collection, pins, the policy, existing bundles or
settings; it does not run Build or GUI. The existing builder intentionally
rejects unrelated dirty documentation: review/authorize those files normally
before any later build rather than loosening R1 guards.

No public ZIP is approved. Third-party notices/Corresponding Source are
incomplete; clean Windows/external Runtime recovery and the new R1 payload's
full Rename/Undo are NOT_VERIFIED. Qt/IME stack overflow remains Unresolved.

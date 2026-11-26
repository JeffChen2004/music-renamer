"""Bounded non-IME frozen-process checks. No GUI monkeypatch or media operation."""
import argparse
import base64
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time


def idle_ui(handle, env):
    """Read-only Windows UI Automation observation; no focus or Invoke action."""
    script = '''[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]::new(HANDLE))
$all = $root.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition)
$rows = @($all | ForEach-Object { [PSCustomObject]@{name=$_.Current.Name; enabled=$_.Current.IsEnabled; type=$_.Current.ControlType.ProgrammaticName} })
ConvertTo-Json -Depth 3 -InputObject $rows
'''.replace("HANDLE", str(int(handle)))
    command = [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
               "-NoProfile", "-NonInteractive", "-EncodedCommand",
               base64.b64encode(script.encode("utf-16-le")).decode("ascii")]
    observation = subprocess.run(command, env=env, capture_output=True, timeout=20)
    if observation.returncode:
        raise RuntimeError(f"UI observation failed: {observation.stderr.decode('utf-8', errors='replace')}")
    rows = json.loads(observation.stdout.decode("utf-8-sig"))
    for name in ("重新命名", "復原"):
        controls = [r for r in rows if r["name"] == name and r["type"] == "ControlType.Button"]
        if len(controls) != 1 or controls[0]["enabled"]:
            raise RuntimeError(f"Unexpected initial media action state: {name}")
    if not any(r["name"] == "尚無預覽" for r in rows):
        raise RuntimeError("Expected no-preview initial GUI state")
    return rows


def windows(pid):
    user = c.WinDLL("user32", use_last_error=True)
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.EnumWindows.argtypes = [callback, w.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    user.IsWindowVisible.argtypes = [w.HWND]
    user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    found = []
    @callback
    def visit(handle, unused):
        owner = w.DWORD()
        user.GetWindowThreadProcessId(handle, c.byref(owner))
        if owner.value == pid and user.IsWindowVisible(handle):
            title, kind = c.create_unicode_buffer(1024), c.create_unicode_buffer(256)
            user.GetWindowTextW(handle, title, 1024)
            user.GetClassNameW(handle, kind, 256)
            if "Music Renamer" in title.value and kind.value.startswith("Qt"):
                found.append((handle, title.value, kind.value))
        return True
    user.EnumWindows(visit, 0)
    return found


def modules(pid):
    class MODULE(c.Structure):
        _fields_ = [(name, w.DWORD) for name in ("dwSize", "th32ModuleID", "th32ProcessID", "GlblcntUsage", "ProccntUsage")]
        _fields_ += [("modBaseAddr", c.c_void_p), ("modBaseSize", w.DWORD), ("hModule", w.HMODULE),
                     ("szModule", w.WCHAR * 256), ("szExePath", w.WCHAR * 260)]
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    kernel.Module32FirstW.argtypes = [w.HANDLE, c.POINTER(MODULE)]
    kernel.Module32NextW.argtypes = [w.HANDLE, c.POINTER(MODULE)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.CreateToolhelp32Snapshot(0x08 | 0x10, pid)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    result = {}
    try:
        item = MODULE()
        item.dwSize = c.sizeof(item)
        more = kernel.Module32FirstW(handle, c.byref(item))
        if not more:
            raise c.WinError(c.get_last_error())
        while more:
            result[item.szModule.lower()] = item.szExePath
            more = kernel.Module32NextW(handle, c.byref(item))
    finally:
        kernel.CloseHandle(handle)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.output.is_absolute() or args.output.exists():
        raise RuntimeError("Use a fresh absolute smoke output directory")
    args.output.mkdir(parents=True)
    exe = args.bundle.resolve() / "MusicRenamer.exe"
    results = []

    def run_case(name, argument_factory, expected, *, seed=False, diagnostics=True):
        directory = args.output / name
        directory.mkdir()
        env = os.environ.copy()
        for key, part in (("APPDATA", "AppData"), ("LOCALAPPDATA", "LocalAppData"),
                          ("TEMP", "Temp"), ("TMP", "Temp")):
            path = directory / part
            path.mkdir(exist_ok=True)
            env[key] = str(path)
        for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "MUSIC_RENAMER_POC_EVIDENCE"):
            env.pop(key, None)
        env["PATH"] = os.pathsep.join([os.path.join(os.environ["SystemRoot"], "System32"), os.environ["SystemRoot"]])
        env["QT_QPA_PLATFORM"] = "windows"
        if diagnostics:
            env["MUSIC_RENAMER_POC_EVIDENCE"] = str(directory)
        folder = directory / "空白 folder"
        folder.mkdir()
        (directory / "not-a-folder.txt").write_text("test", encoding="utf-8")
        if seed:
            # Synthetic, isolated configuration only; never copy user settings.
            from music_renamer_core.naming_library import NamingLibrary, serialize_naming_library
            from music_renamer_gui.settings import ApplicationSettings, ApplicationSettingsStore
            catalog = directory / "AppData/Music Renamer/naming-settings.json"
            catalog.parent.mkdir()
            catalog.write_text(serialize_naming_library(NamingLibrary()), encoding="utf-8")
            ApplicationSettingsStore(catalog.with_name("settings.json")).save(ApplicationSettings())
        protected = directory / "AppData/Music Naming"
        protected.mkdir()
        sentinel = protected / "keep.txt"
        sentinel.write_text("Do not initialize or modify the Shared Store", encoding="utf-8")
        before = {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in (directory / "AppData").rglob("*") if p.is_file()}
        arguments = argument_factory(folder, directory)
        command = [str(exe), *arguments]
        result = dict(name=name, command=command, cwd=str(directory), path=env["PATH"], expected_exit=expected)
        with (directory / "stdout.txt").open("w", encoding="utf-8") as stdout, (directory / "stderr.txt").open("w", encoding="utf-8") as stderr:
            process = subprocess.Popen(command, cwd=directory, env=env, stdout=stdout, stderr=stderr)
            result["waited_pid"] = process.pid
            try:
                if expected == 0:
                    deadline = time.monotonic() + 15
                    observed = []
                    while time.monotonic() < deadline and process.poll() is None:
                        observed = windows(process.pid)
                        if observed:
                            break
                        time.sleep(0.1)
                    if not observed:
                        raise RuntimeError("No native Qt main window; stop GUI matrix")
                    time.sleep(0.5)
                    loaded = modules(process.pid)
                    required = {"qwindows.dll", "python312.dll", "qt6core.dll", "qt6gui.dll", "qt6widgets.dll"}
                    if not required <= loaded.keys():
                        raise RuntimeError(f"Missing loaded runtime modules: {required - loaded.keys()}")
                    if any(args.bundle.resolve() not in Path(loaded[key]).resolve().parents for key in required):
                        raise RuntimeError("Runtime DLL loaded from outside bundle")
                    result["loaded_runtime"] = {key: loaded[key] for key in sorted(required)}
                    result["loaded_qt_and_runtime"] = {key: value for key, value in loaded.items()
                        if key.startswith(("qt", "qwindows", "msvcp", "vcruntime", "opengl"))}
                    if {"qpdf.dll", "qt6pdf.dll", "opengl32sw.dll"} & loaded.keys():
                        raise RuntimeError("Excluded Qt module loaded unexpectedly")
                    ui = idle_ui(observed[0][0], env)
                    (directory / "initial-ui.json").write_text(json.dumps(ui, ensure_ascii=False, indent=2), encoding="utf-8")
                    result["initial_ui"] = "PASS: no preview, Rename and Undo disabled; read-only UIA"
                    result["window"] = [dict(title=title, window_class=kind) for _, title, kind in observed]
                    user = c.WinDLL("user32", use_last_error=True)
                    user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
                    for handle, _, _ in observed:
                        if not user.PostMessageW(handle, 0x0010, 0, 0):
                            raise c.WinError(c.get_last_error())
                    result["close"] = "WM_CLOSE requested; no GUI/input hooks"
                code = process.wait(timeout=15)
                result["exit_raw"] = code
                result["exit_hex"] = f"0x{code & 0xFFFFFFFF:08X}"
                if code != expected:
                    raise RuntimeError(f"Unexpected exit {code}; stop matrix, do not retry")
            except Exception as error:
                result["error"] = str(error)
                result["exit_raw"] = process.poll()
                result["still_running"] = process.poll() is None
                result["cleanup"] = "Stopped matrix; no forced termination/restart"
                (directory / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                raise
        if expected == 2:
            assert "error:" in (directory / "stderr.txt").read_text(encoding="utf-8").lower()
            assert not windows(process.pid)
        if diagnostics:
            runtime = json.loads((directory / "runtime-paths.json").read_text(encoding="utf-8"))
            assert runtime["frozen"] and runtime["package_version"] == "0.5.0" and runtime["qt"] == "6.11.2"
            assert runtime["pid"] == process.pid, "PID chain needs separate evidence; do not guess"
            assert Path(runtime["catalog"]) == directory / "AppData/Music Renamer/naming-settings.json"
            assert Path(runtime["settings"]) == directory / "AppData/Music Renamer/settings.json"
            assert Path(runtime["shared_default"]) == directory / "AppData/Music Naming/naming-settings.json"
            for key in ("core", "gui"):
                assert args.bundle.resolve() in Path(runtime[key]).resolve().parents
            assert runtime["argv"][1:] == arguments
            result["runtime_paths"] = "PASS: executed inside frozen interpreter; path lookup only, no Shared Store IO"
        else:
            assert not (directory / "runtime-paths.json").exists()
        after = {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in (directory / "AppData").rglob("*") if p.is_file()}
        assert before == after, "Settings created, reset or modified without explicit action"
        assert not any(folder.iterdir())
        result.update(status="PASS", appdata_unchanged=True, folder_empty=True)
        (directory / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        results.append(result)
        (args.output / "smoke-results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(name + ": PASS", flush=True)

    for name, factory in (
        ("invalid-missing-value", lambda f, d: ["--folder"]),
        ("invalid-relative", lambda f, d: ["--folder", "relative"]),
        ("invalid-missing-directory", lambda f, d: ["--folder", str(d / "missing")]),
        ("invalid-file", lambda f, d: ["--folder", str(d / "not-a-folder.txt")]),
        ("invalid-unknown", lambda f, d: ["--unknown"]),
    ):
        run_case(name, factory, 2)
    run_case("native-no-args", lambda f, d: [], 0)
    run_case("native-folder-existing-config", lambda f, d: ["--folder", str(f) + "\\"], 0, seed=True)
    run_case("native-diagnostics-off", lambda f, d: ["--folder", str(f)], 0, diagnostics=False)


if __name__ == "__main__":
    main()

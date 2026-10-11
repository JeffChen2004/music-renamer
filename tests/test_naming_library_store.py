"""Windows NTFS tests. Run with --basetemp outside the repository/APPDATA."""

import hashlib
import json
import multiprocessing as mp
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from contextlib import contextmanager
from pathlib import Path

import pytest

from music_renamer_core import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibrary,
    NamingLibraryStore, NamingLibraryStoreError, TemplateDefinition,
    default_naming_library_path, serialize_naming_library,
)
from music_renamer_core import naming_library_store as module

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Real Windows LockFileEx/NTFS required")


@pytest.fixture
def store(tmp_path):
    repository = Path(__file__).resolve().parents[1]
    assert not tmp_path.resolve().is_relative_to(repository), "Use an external --basetemp"
    return NamingLibraryStore(tmp_path / "naming.json")


def error(code, action):
    with pytest.raises(NamingLibraryStoreError) as caught:
        action()
    assert caught.value.code == code
    return caught.value


def draft(library, name="Edited"):
    return library.add_template(TemplateDefinition("custom.one", name, "【{artist}】 {title}"))


def _lock_owner(path, acquired, release):
    store = NamingLibraryStore(path)
    api = store._windows()
    with store._location(api) as canonical, store._lock(api, canonical, 5, None):
        acquired.set()
        if not release.wait(15):
            raise RuntimeError("Parent did not release test owner")


def _writer(path, start, ready, results, candidate, token):
    sys.dont_write_bytecode = True
    ready.set()
    if not start.wait(15):
        raise RuntimeError("No start signal")
    store = NamingLibraryStore(path)
    try:
        if token is None:
            loaded = store.initialize(candidate)
        else:
            loaded = store.save(candidate, token)
        results.put(("success", loaded.token.revision))
    except NamingLibraryStoreError as exc:
        results.put((exc.code, None))


def test_missing_load_has_no_side_effects(store):
    deep = NamingLibraryStore(store.path.parent / "absent" / "nested" / "library.json")
    before = set(store.path.parent.iterdir())
    missing = deep.load()
    assert isinstance(missing, MissingNamingLibrary)
    assert missing.path == deep.path
    assert set(store.path.parent.iterdir()) == before
    error("missing", lambda: deep.save(NamingLibrary(), None))
    assert set(store.path.parent.iterdir()) == before


def test_initialize_save_reload_revision_hash_unicode_and_immutable_snapshot(store):
    original = store.initialize(NamingLibrary())
    candidate = draft(original.library, "日本語")
    loaded = store.save(candidate, original.token)
    assert loaded == store.load()
    assert loaded.library.templates[0].display_name == "日本語"
    assert loaded.token.revision == 1
    assert loaded.token.path == Path(os.path.normcase(str(store.path)))
    assert loaded.token.sha256 == hashlib.sha256(store.path.read_bytes()).hexdigest()
    assert original.library.templates == () and original.library.revision == 0
    assert candidate.revision == 0
    assert store.path.with_name(store.path.name + ".lock").is_file()
    for instance, field in ((loaded, "library"), (loaded.token, "revision"), (loaded.library, "templates")):
        with pytest.raises(FrozenInstanceError):
            setattr(instance, field, None)
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))


def test_only_initialize_creates_parent_and_never_replaces_existing(store):
    deep = NamingLibraryStore(store.path.parent / "a" / "b" / "library.json")
    deep.initialize(NamingLibrary())
    original = deep.path.read_bytes()
    error("already_exists", lambda: deep.initialize(NamingLibrary()))
    assert deep.path.read_bytes() == original
    deep.path.write_bytes(b"corrupt")
    error("already_exists", lambda: deep.initialize(NamingLibrary()))
    assert deep.path.read_bytes() == b"corrupt"


@pytest.mark.parametrize("raw,code", [
    (b"{", "invalid_document"), (b"\xff", "invalid_document"),
    (b'{"revision":0,"revision":0}', "invalid_document"),
    (serialize_naming_library(replace(NamingLibrary(), revision=0)).replace('"schema_version": 1', '"schema_version": 2').encode(), "unsupported_schema"),
])
def test_invalid_load_not_defaults_or_overwritten(store, raw, code):
    store.path.write_bytes(raw)
    before = set(store.path.parent.iterdir())
    caught = error(code, store.load)
    assert caught.cause is not None
    assert store.path.read_bytes() == raw
    assert set(store.path.parent.iterdir()) == before


@pytest.mark.parametrize("target", ["revision", "bytes", "path"])
def test_cas_rejects_changes_without_mutating_draft(store, target):
    first = store.initialize(NamingLibrary())
    candidate = draft(first.library)
    token = first.token
    if target == "revision":
        store.save(first.library, token)
    elif target == "bytes":
        store.path.write_bytes(store.path.read_bytes() + b" \n")
    else:
        token = replace(token, path=store.path.parent / "other.json")
    before = store.path.read_bytes()
    error("stale_save", lambda: store.save(candidate, token))
    assert store.path.read_bytes() == before
    assert candidate.revision == 0 and candidate.templates[0].display_name == "Edited"


def test_candidate_revision_and_overflow(store):
    first = store.initialize(NamingLibrary())
    error("invalid_document", lambda: store.save(replace(first.library, revision=1), first.token))
    error("invalid_document", lambda: store.save({}, first.token))
    store.path.write_text(serialize_naming_library(NamingLibrary(revision=2**63 - 1)), encoding="utf-8")
    loaded = store.load()
    before = store.path.read_bytes()
    error("revision_overflow", lambda: store.save(loaded.library, loaded.token))
    assert store.path.read_bytes() == before
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))


def test_initialize_requires_revision_zero(store):
    error("invalid_document", lambda: store.initialize(NamingLibrary(revision=1)))
    assert not store.path.exists()


@pytest.mark.parametrize("initialize", [True, False])
def test_real_two_process_init_and_cas(store, initialize):
    ctx = mp.get_context("spawn")
    start, ready = ctx.Event(), [ctx.Event(), ctx.Event()]
    results = ctx.Queue()
    if initialize:
        candidate, token = NamingLibrary(), None
    else:
        base = store.initialize(NamingLibrary())
        candidate, token = draft(base.library), base.token
    processes = [ctx.Process(target=_writer, args=(str(store.path), start, ready[index], results, candidate, token))
                 for index in range(2)]
    try:
        for process in processes:
            process.start()
        assert all(event.wait(10) for event in ready)
        start.set()
        outcomes = [results.get(timeout=15)[0] for _ in processes]
        assert sorted(outcomes) == sorted(["success", "already_exists" if initialize else "stale_save"])
        for process in processes:
            process.join(10)
            assert process.exitcode == 0
        final = store.load()
        assert final.token.revision == (0 if initialize else 1)
        assert final.library == (candidate if initialize else replace(candidate, revision=1))
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
            process.join(10)
        results.close()
        results.join_thread()


@pytest.mark.parametrize("crash", [False, True])
def test_real_owner_timeout_cancellation_and_release(store, crash):
    loaded = store.initialize(NamingLibrary())
    ctx = mp.get_context("spawn")
    acquired, release = ctx.Event(), ctx.Event()
    owner = ctx.Process(target=_lock_owner, args=(str(store.path), acquired, release))
    owner.start()
    try:
        assert acquired.wait(10)
        assert store.load() == loaded  # Readers do not need the sidecar lock.
        alias = NamingLibraryStore(str(store.path).upper())
        error("lock_timeout", lambda: alias.save(loaded.library, loaded.token, timeout=0.05))
        calls = 0
        def cancel():
            nonlocal calls
            calls += 1
            return calls >= 3  # cancellation after the first failed native lock attempt
        error("cancelled_before_commit", lambda: store.save(loaded.library, loaded.token, cancel=cancel))
        api = store._windows()
        with store._location(api) as canonical:
            with pytest.raises(PermissionError):
                canonical.with_name(canonical.name + ".lock").unlink()
        assert store.load() == loaded
        if crash:
            owner.terminate()
        else:
            release.set()
        owner.join(10)
        assert not owner.is_alive()
        assert store.save(loaded.library, loaded.token).token.revision == 1
    finally:
        if owner.is_alive():
            release.set()
            owner.terminate()
        owner.join(10)


@pytest.mark.parametrize("fault", ["temp", "fdopen", "write", "flush", "fsync", "replace"])
def test_precommit_io_failures_preserve_original_and_release_lock(store, monkeypatch, fault):
    first = store.initialize(NamingLibrary())
    original = store.path.read_bytes()
    def fail(*args, **kwargs):
        raise PermissionError("injected failure")
    with monkeypatch.context() as patch:
        if fault == "temp":
            patch.setattr(module.tempfile, "mkstemp", fail)
        elif fault == "fdopen":
            patch.setattr(module.os, "fdopen", fail)
        elif fault in ("write", "flush"):
            real = module.os.fdopen
            class BrokenWriter:
                def __init__(self, fd, mode): self.file = real(fd, mode)
                def __enter__(self): return self
                def __exit__(self, *args): self.file.close()
                def write(self, raw):
                    if fault == "write": fail()
                    return self.file.write(raw)
                def flush(self): fail()
            patch.setattr(module.os, "fdopen", BrokenWriter)
        else:
            patch.setattr(module.os, fault, fail)
        error("permission_denied", lambda: store.save(draft(first.library), first.token))
    assert store.path.read_bytes() == original
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))
    assert store.save(first.library, first.token).token.revision == 1


def test_verification_failure_is_unknown_not_false_failure_or_retry(store, monkeypatch):
    first = store.initialize(NamingLibrary())
    read = store._read
    count = 0
    def fail_after_publish(api, path):
        nonlocal count
        count += 1
        if count == 2:
            raise PermissionError("verification denied")
        return read(api, path)
    with monkeypatch.context() as patch:
        patch.setattr(store, "_read", fail_after_publish)
        error("commit_outcome_unknown", lambda: store.save(first.library, first.token))
    current = store.load()
    assert current.token.revision == 1
    error("stale_save", lambda: store.save(first.library, first.token))


def test_replace_error_after_effect_is_unknown(store, monkeypatch):
    first = store.initialize(NamingLibrary())
    real = module.os.replace
    def replaced_then_error(source, destination):
        real(source, destination)
        raise OSError("lost acknowledgement")
    monkeypatch.setattr(module.os, "replace", replaced_then_error)
    error("commit_outcome_unknown", lambda: store.save(first.library, first.token))
    assert store.load().token.revision == 1


def test_cancellation_at_publication_keeps_original(store, monkeypatch):
    first = store.initialize(NamingLibrary())
    cancelled = False
    fsync = module.os.fsync
    def sync_then_cancel(fd):
        nonlocal cancelled
        fsync(fd)
        cancelled = True
    monkeypatch.setattr(module.os, "fsync", sync_then_cancel)
    error("cancelled_before_commit", lambda: store.save(first.library, first.token, cancel=lambda: cancelled))
    assert store.load() == first
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))


def test_cancellation_after_publish_returns_committed_result(store, monkeypatch):
    first = store.initialize(NamingLibrary())
    cancelled = False
    real = module.os.replace
    def publish_then_cancel(source, destination):
        nonlocal cancelled
        real(source, destination)
        cancelled = True
    monkeypatch.setattr(module.os, "replace", publish_then_cancel)
    assert store.save(first.library, first.token, cancel=lambda: cancelled).token.revision == 1


def test_real_busy_handle_and_read_only_destination(store):
    first = store.initialize(NamingLibrary())
    api = store._windows()
    with api.opened(store.path, access=0x80000000, share=0):
        error("busy", store.load)
    os.chmod(store.path, 0o444)
    try:
        error("permission_denied", lambda: store.save(first.library, first.token))
        assert store.load() == first
    finally:
        os.chmod(store.path, 0o666)


def test_lock_handle_noninheritable(store):
    import ctypes
    from ctypes import wintypes
    store.initialize(NamingLibrary())
    api = store._windows()
    function = api.dll.GetHandleInformation
    function.argtypes, function.restype = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL
    with api.opened(store.path.with_name(store.path.name + ".lock"), access=0xC0000000) as handle:
        flags = wintypes.DWORD()
        api.check(function(handle, ctypes.byref(flags)))
        assert flags.value & 1 == 0


def test_real_parent_acl_denial_preserves_existing_settings(store):
    restricted = store.path.parent / "acl-fixture"
    restricted.mkdir()
    isolated = NamingLibraryStore(restricted / "library.json")
    first = isolated.initialize(NamingLibrary())
    original = isolated.path.read_bytes()
    identity = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command",
         "[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value"],
        capture_output=True, text=True, check=True).stdout.strip()
    denied = subprocess.run(["icacls", str(restricted), "/deny", "*" + identity + ":(W)"], capture_output=True)
    assert denied.returncode == 0, denied.stderr
    try:
        error("permission_denied", lambda: isolated.save(first.library, first.token))
        assert isolated.path.read_bytes() == original
    finally:
        restored = subprocess.run(["icacls", str(restricted), "/remove:d", "*" + identity], capture_output=True)
        assert restored.returncode == 0, restored.stderr


def test_short_path_alias_rejected_instead_of_using_second_lock(store):
    import ctypes
    from ctypes import wintypes
    store.initialize(NamingLibrary())
    api = store._windows()
    function = api.dll.GetShortPathNameW
    function.argtypes, function.restype = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD], wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    api.check(function(str(store.path), buffer, len(buffer)))
    short = Path(buffer.value)
    if short == store.path:
        pytest.skip("This NTFS volume does not provide an 8.3 alias for the fixture")
    error("unsupported_path", NamingLibraryStore(short).load)
    assert len(list(store.path.parent.glob("*.lock"))) == 1


def test_orphan_temporary_file_is_not_restored_or_deleted(store):
    orphan = store.path.parent / ".naming-library-abandoned.tmp"
    raw = serialize_naming_library(NamingLibrary(revision=9)).encode()
    orphan.write_bytes(raw)
    assert isinstance(store.load(), MissingNamingLibrary)
    assert store.initialize(NamingLibrary()).token.revision == 0
    assert orphan.read_bytes() == raw


def test_init_os_no_replace_guard_against_external_creation(store, monkeypatch):
    real = module.os.rename
    def external_entry_then_publish(source, destination):
        destination.write_bytes(b"external file")
        real(source, destination)
    monkeypatch.setattr(module.os, "rename", external_entry_then_publish)
    error("already_exists", lambda: store.initialize(NamingLibrary()))
    assert store.path.read_bytes() == b"external file"


@pytest.mark.parametrize("path", ["relative.json", r"\\server\share\x.json", r"\\?\C:\x.json", "C:/x.json:stream", "C:/x./a.json", "C:/NUL.json"])
def test_unsupported_paths_rejected(path):
    error("unsupported_path", lambda: NamingLibraryStore(path))


def test_default_path_no_io_or_cwd_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "missing"))
    assert default_naming_library_path() == tmp_path / "missing" / "Music Naming" / "naming-settings.json"
    assert not (tmp_path / "missing").exists()
    for value in ("", "relative"):
        monkeypatch.setenv("APPDATA", value)
        error("path_unavailable", default_naming_library_path)


def test_unsupported_platform_and_filesystem_fail_closed(store, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(module.os, "name", "posix")
        error("unsupported_platform", store.load)
    def reject(*args):
        raise NamingLibraryStoreError("unsupported_filesystem", "path", store.path)
    monkeypatch.setattr(module._Windows, "filesystem", reject)
    error("unsupported_filesystem", lambda: store.initialize(NamingLibrary()))
    assert not store.path.exists()
    assert not store.path.with_name(store.path.name + ".lock").exists()


def test_case_alias_uses_same_token_and_sidecar(store):
    first = store.initialize(NamingLibrary())
    alias = NamingLibraryStore(str(store.path).upper())
    assert alias.load() == first
    assert alias.save(first.library, first.token).token.revision == 1
    assert len(list(store.path.parent.glob("*.lock"))) == 1


def test_canonicalization_preserves_unicode_path_spelling(store):
    directory = store.path.parent / "İ音樂"
    directory.mkdir()
    unicode_store = NamingLibraryStore(directory / "İ設定.json")
    first = unicode_store.initialize(NamingLibrary())
    assert first.token.path.name == "İ設定.json"
    assert first.token.path.parent.name == "İ音樂"
    assert unicode_store.save(first.library, first.token).token.revision == 1
    assert len(list(directory.glob("*.json"))) == 1


def test_hardlinks_rejected(store):
    store.initialize(NamingLibrary())
    other = store.path.with_name("alias.json")
    os.link(store.path, other)
    error("unsupported_path", NamingLibraryStore(other).load)
    error("unsupported_path", store.load)


def test_reparse_directory_rejected(store):
    target = store.path.parent / "real"
    target.mkdir()
    junction = store.path.parent / "junction"
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target)], capture_output=True)
    assert result.returncode == 0, result.stderr
    try:
        error("unsupported_path", NamingLibraryStore(junction / "library.json").load)
    finally:
        junction.rmdir()


def test_no_import_activation_and_no_media_legacy_mutation(store, monkeypatch):
    media, legacy = store.path.parent / "sample.opus", store.path.parent / "legacy.json"
    media.write_bytes(b"audio with metadata")
    legacy.write_bytes(b'{"schema_version":3}')
    before = (media.read_bytes(), legacy.read_bytes())
    first = store.initialize(NamingLibrary())
    store.save(draft(first.library), first.token)
    assert (media.read_bytes(), legacy.read_bytes()) == before
    code = "import sys, music_renamer_core; assert not any(n.startswith(('PySide6', 'music_renamer_gui')) for n in sys.modules)"
    assert subprocess.run([sys.executable, "-B", "-c", code], capture_output=True).returncode == 0


@pytest.mark.parametrize("timeout", [True, -1, float("inf"), float("nan"), "1"])
def test_invalid_timeout_has_no_io(store, timeout):
    error_before = set(store.path.parent.iterdir())
    with pytest.raises(ValueError):
        store.initialize(NamingLibrary(), timeout=timeout)
    assert set(store.path.parent.iterdir()) == error_before


def test_invalid_result_types_reject_mutable_references(store):
    with pytest.raises(ValueError):
        LibraryToken(store.path, True, "0" * 64)
    with pytest.raises(ValueError):
        LoadedNamingLibrary({}, LibraryToken(store.path, 0, "0" * 64))


@pytest.mark.parametrize("scenario,timeout,expected_attempts,success", [
    ("expired", 0.01, 1, False),
    ("zero_available", 0, 1, True),
    ("zero_occupied", 0, 1, False),
    ("retry", 0.01, 2, True),
])
def test_deterministic_lock_deadline_and_first_attempt(store, monkeypatch, scenario, timeout,
                                                     expected_attempts, success):
    first = store.initialize(NamingLibrary())
    original = store.path.read_bytes()
    api = store._windows()
    native_lock, opened = api.dll.LockFileEx, api.opened
    lock_path = store.path.with_name(store.path.name + ".lock")
    now, attempts, closed, publications = [0.0], [], [], []
    publish = store._publish

    def attempt(*args):
        attempts.append(now[0])
        if scenario == "zero_available" or len(attempts) > 1:
            return native_lock(*args)
        api.c.set_last_error(33)
        return 0

    def advance(_):
        now[0] = 1.0 if scenario == "expired" else 0.005

    @contextmanager
    def tracked_open(path, **kwargs):
        try:
            with opened(path, **kwargs) as handle:
                yield handle
        finally:
            if path == lock_path:
                closed.append(True)

    def tracked_publish(*args, **kwargs):
        publications.append(True)
        return publish(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store, "_windows", lambda: api)
        patch.setattr(api, "opened", tracked_open)
        patch.setattr(api.dll, "LockFileEx", attempt)
        patch.setattr(module.time, "monotonic", lambda: now[0])
        patch.setattr(module.time, "sleep", advance)
        patch.setattr(store, "_publish", tracked_publish)
        if success:
            current = store.save(first.library, first.token, timeout=timeout)
            assert current.token.revision == 1
        else:
            caught = error("lock_timeout", lambda: store.save(first.library, first.token, timeout=timeout))
            assert caught.operation == "lock"
            assert store.path.read_bytes() == original
            current = first
    assert len(attempts) == expected_attempts
    assert len(closed) == 1
    assert len(publications) == int(success)
    # An exclusive open proves the sidecar handle really closed, not just unlocked.
    with api.opened(lock_path, access=0xC0000000, share=0):
        pass
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))
    assert store.save(current.library, current.token).token.revision == current.token.revision + 1


@pytest.mark.parametrize("operation", ["initialize", "save", "save_loaded_escaped_json"])
def test_surrogate_encoding_is_structured_and_preserves_settings(store, monkeypatch, operation):
    candidate = draft(NamingLibrary(), "\ud800")
    original = None
    if operation == "save":
        loaded = store.initialize(NamingLibrary())
        original = store.path.read_bytes()
    elif operation == "save_loaded_escaped_json":
        # Valid UTF-8 JSON with an escaped surrogate, admitted by the Phase 1 parser.
        document = json.loads(serialize_naming_library(candidate))
        original = json.dumps(document, ensure_ascii=True).encode("utf-8")
        store.path.write_bytes(original)
        loaded = store.load()
        assert loaded.library.templates[0].display_name == "\ud800"
        candidate = loaded.library

    def unexpected_publication(*args, **kwargs):
        pytest.fail("Encoding failure must precede publication")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_publish", unexpected_publication)
        if operation == "initialize":
            caught = error("invalid_document", lambda: store.initialize(candidate))
        else:
            caught = error("invalid_document", lambda: store.save(candidate, loaded.token))
    assert caught.operation == "validate"
    assert caught.path == store.path
    assert isinstance(caught.cause, UnicodeEncodeError)
    assert caught.__cause__ is caught.cause
    assert candidate.templates[0].display_name == "\ud800" and candidate.revision == 0
    if original is None:
        assert not store.path.exists()
        loaded = store.initialize(NamingLibrary())
    else:
        assert store.path.read_bytes() == original
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))
    # Recovery uses the same token: the failed operation committed nothing and released its lock.
    valid = draft(NamingLibrary(revision=loaded.token.revision), "繁體中文・日本語・𝄞・😀")
    committed = store.save(valid, loaded.token)
    assert committed.library.templates[0].display_name == "繁體中文・日本語・𝄞・😀"
    assert committed.token.revision == loaded.token.revision + 1
    assert store.load() == committed

"""Binding contract and real Windows store tests; use external --basetemp."""

import hashlib
import json
import multiprocessing as mp
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import pytest

from music_renamer_core import naming_library_store as files
from music_renamer_gui.naming_binding import (
    BindingToken, LoadedNamingBinding, MissingNamingBinding, NamingBinding,
    NamingBindingError, NamingBindingStore, NamingMode, default_naming_binding_path,
    parse_naming_binding, serialize_naming_binding,
)


def shared(path):
    return NamingBinding(NamingMode.SHARED, str(path), "custom.brackets")


def fails(code, action):
    with pytest.raises(NamingBindingError) as caught:
        action()
    assert caught.value.code == code
    return caught.value


@pytest.fixture
def store(tmp_path):
    if os.name != "nt":
        pytest.skip("Native Windows NTFS required")
    assert not tmp_path.resolve().is_relative_to(Path(__file__).resolve().parents[1])
    return NamingBindingStore(tmp_path / "binding.json")


def test_round_trip_modes_unicode_and_immutable(tmp_path):
    for binding in (NamingBinding(), shared(tmp_path / "日本語繁體中文" / "library.json")):
        text = serialize_naming_binding(binding)
        assert parse_naming_binding(text) == binding
        assert serialize_naming_binding(parse_naming_binding(text)) == text
        with pytest.raises(FrozenInstanceError):
            binding.mode = NamingMode.SHARED
    assert NamingBinding().library_path is None
    assert "日本語繁體中文" in serialize_naming_binding(shared(tmp_path / "日本語繁體中文" / "library.json"))


@pytest.mark.parametrize("changes", [
    {"mode": "shared"}, {"mode": []}, {"library_path": "C:\\library.json"},
    {"selected_template_id": "builtin.music-renamer"}, {"schema_version": True},
    {"schema_version": "1"},
])
def test_invalid_model_fields(changes):
    fails("invalid_document", lambda: replace(NamingBinding(), **changes))


@pytest.mark.parametrize("template_id", [None, "", "with space", "日本語", ".bad", "x" * 129, [], True])
def test_shared_id_admission_reuses_core(tmp_path, template_id):
    fails("invalid_document", lambda: NamingBinding(NamingMode.SHARED, str(tmp_path / "library.json"), template_id))


@pytest.mark.parametrize("path", [None, [], "relative.json", "C:relative.json", "%APPDATA%\\library.json",
                                        "C:\\bad.\\library.json", "C:\\NUL.json", "C:\\x:stream", "\\\\server\\share\\library.json"])
def test_invalid_shared_path(path):
    fails("invalid_document", lambda: NamingBinding(NamingMode.SHARED, path, "custom.one"))


@pytest.mark.parametrize("raw", ["{", "[]", "null", "{}", '{"x":{"a":1,"a":2}}'])
def test_invalid_json(raw):
    fails("invalid_document", lambda: parse_naming_binding(raw))


@pytest.mark.parametrize("field,value", [("schema_version", True), ("mode", False),
                                         ("mode", "unknown"), ("library_path", {}),
                                         ("selected_template_id", [])])
def test_wrong_json_types(field, value):
    document = json.loads(serialize_naming_binding(NamingBinding()))
    document[field] = value
    fails("invalid_document", lambda: parse_naming_binding(json.dumps(document)))


def test_strict_schema_duplicate_fields_and_no_library_lookup(tmp_path):
    raw = serialize_naming_binding(NamingBinding())
    fails("unsupported_schema", lambda: parse_naming_binding(raw.replace('"schema_version": 1', '"schema_version": 2')))
    fails("invalid_document", lambda: parse_naming_binding(raw.replace('"mode":', '"extra": 1, "mode":')))
    fails("invalid_document", lambda: parse_naming_binding(raw.replace('"mode":', '"mode": "legacy_local", "mode":')))
    binding = shared(tmp_path / "absent" / "library.json")
    assert parse_naming_binding(serialize_naming_binding(binding)) == binding
    assert not (tmp_path / "absent").exists()


def test_default_path_no_cwd_or_io(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "absent"))
    assert default_naming_binding_path() == tmp_path / "absent" / "Music Renamer" / "naming-binding.json"
    assert not (tmp_path / "absent").exists()
    for value in ("", "relative"):
        monkeypatch.setenv("APPDATA", value)
        fails("path_unavailable", default_naming_binding_path)


@pytest.mark.parametrize("value", [None, {}, []])
def test_result_models_reject_mutable_references(tmp_path, value):
    token = BindingToken(tmp_path / "binding.json", "0" * 64)
    fails("invalid_document", lambda: LoadedNamingBinding(value, token))
    fails("invalid_document", lambda: LoadedNamingBinding(NamingBinding(), value))
    fails("invalid_document", lambda: MissingNamingBinding(value))


def test_missing_load_creates_nothing(store):
    deep = NamingBindingStore(store.path.parent / "absent" / "binding.json")
    before = set(store.path.parent.iterdir())
    assert deep.load() == MissingNamingBinding(deep.path)
    assert set(store.path.parent.iterdir()) == before


def test_save_reload_token_and_side_effect_boundaries(store):
    settings = store.path.parent / "settings.json"
    audio = store.path.parent / "audio.opus"
    settings.write_bytes(b"legacy settings unchanged")
    audio.write_bytes(b"audio unchanged")
    library = store.path.parent / "missing-library" / "shared.json"
    first = store.save(NamingBinding(), store.load())
    updated = store.save(shared(library), first.token)
    assert updated == store.load()
    assert updated.token.sha256 == hashlib.sha256(store.path.read_bytes()).hexdigest()
    assert first.binding == NamingBinding()
    assert first.token != updated.token
    assert not library.parent.exists()
    assert settings.read_bytes() == b"legacy settings unchanged"
    assert audio.read_bytes() == b"audio unchanged"
    assert store.path.with_name(store.path.name + ".lock").is_file()
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))


@pytest.mark.parametrize("raw,code", [(b"{", "invalid_document"), (b"\xff", "invalid_document"),
    (serialize_naming_binding(NamingBinding()).replace('"schema_version": 1', '"schema_version": 2').encode(), "unsupported_schema")])
def test_bad_load_not_missing_or_overwritten(store, raw, code):
    missing = store.load()
    store.path.write_bytes(raw)
    error = fails(code, store.load)
    assert error.operation == "load" and error.cause is not None
    fails("already_exists", lambda: store.save(NamingBinding(), missing))
    assert store.path.read_bytes() == raw


def test_stale_token_external_bytes_and_missing(store):
    first = store.save(NamingBinding(), store.load())
    candidate = shared(store.path.parent / "library.json")
    store.path.write_bytes(store.path.read_bytes() + b" \n")
    before = store.path.read_bytes()
    fails("stale_binding", lambda: store.save(candidate, first.token))
    assert store.path.read_bytes() == before
    loaded = store.load()
    wrong_path = replace(loaded.token, path=store.path.parent / "other.json")
    fails("stale_binding", lambda: store.save(candidate, wrong_path))
    store.path.unlink()
    fails("missing", lambda: store.save(candidate, loaded.token))


@pytest.mark.parametrize("fault", ["write", "fsync", "replace", "permission"])
def test_precommit_failure_preserves_old_bytes_and_releases_lock(store, monkeypatch, fault):
    first = store.save(NamingBinding(), store.load())
    before = store.path.read_bytes()
    def broken(*args, **kwargs):
        if fault == "permission":
            raise PermissionError("denied")
        raise OSError("injected failure")
    with monkeypatch.context() as patch:
        if fault == "write":
            patch.setattr(files.os, "fdopen", broken)
        else:
            patch.setattr(files.os, "fsync" if fault == "fsync" else "replace", broken)
        caught = fails("permission_denied" if fault == "permission" else "io_error",
                       lambda: store.save(shared(store.path.parent / "library.json"), first.token))
        assert caught.cause is not None
    assert store.path.read_bytes() == before
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))
    assert store.save(NamingBinding(), first.token, timeout=0) == store.load()


def test_unknown_after_publication_requires_reload(store, monkeypatch):
    first = store.save(NamingBinding(), store.load())
    read = store._read
    calls = 0
    def fail_verify(api, path):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("verify unavailable")
        return read(api, path)
    with monkeypatch.context() as patch:
        patch.setattr(store, "_read", fail_verify)
        caught = fails("commit_outcome_unknown", lambda: store.save(shared(store.path.parent / "library.json"), first.token))
        assert caught.operation == "verify"
    assert store.load().binding.mode is NamingMode.SHARED
    fails("stale_binding", lambda: store.save(NamingBinding(), first.token))


def test_replace_error_after_effect_is_unknown(store, monkeypatch):
    first = store.save(NamingBinding(), store.load())
    original = files.os.replace
    def replace_then_fail(source, destination):
        original(source, destination)
        raise OSError("acknowledgement lost")
    with monkeypatch.context() as patch:
        patch.setattr(files.os, "replace", replace_then_fail)
        fails("commit_outcome_unknown", lambda: store.save(shared(store.path.parent / "library.json"), first.token))
    assert store.load().binding.mode is NamingMode.SHARED


@pytest.mark.parametrize("creating", [True, False])
def test_publication_cancellation_and_encoding_failures(store, monkeypatch, creating):
    expected = store.load() if creating else store.save(NamingBinding(), store.load()).token
    before = None if creating else store.path.read_bytes()
    caught = fails("invalid_document", lambda: store.save(shared(store.path.parent / "\ud800.json"), expected))
    assert caught.operation == "validate" and isinstance(caught.cause, UnicodeError)
    publish = store._files._publish
    def cancelled_publish(path, raw, *, initialize, cancel):
        return publish(path, raw, initialize=initialize, cancel=lambda: True)
    with monkeypatch.context() as patch:
        patch.setattr(store._files, "_publish", cancelled_publish)
        fails("cancelled_before_commit", lambda: store.save(NamingBinding(), expected))
    assert (None if not store.path.exists() else store.path.read_bytes()) == before
    assert not list(store.path.parent.glob(".naming-library-*.tmp"))
    assert store.save(NamingBinding(), expected, timeout=0) == store.load()


def test_publication_late_cancel_returns_committed_result(store):
    first = store.save(NamingBinding(), store.load())
    def cancel():
        return store.path.read_bytes() != serialize_naming_binding(NamingBinding()).encode()
    committed = store.save(shared(store.path.parent / "library.json"), first.token, cancel=cancel)
    assert cancel() and committed == store.load()


@pytest.mark.parametrize("failure,code", [(PermissionError("denied"), "permission_denied"),
                                         (OSError("unavailable"), "io_error")])
def test_load_io_errors_not_missing(store, monkeypatch, failure, code):
    def broken():
        raise failure
    monkeypatch.setattr(store._files, "_windows", broken)
    caught = fails(code, store.load)
    assert caught.operation == "load" and caught.path == store.path


def test_case_alias_and_hardlink_admission(store):
    first = store.save(NamingBinding(), store.load())
    alias = NamingBindingStore(str(store.path).upper())
    assert alias.load().token == first.token
    updated = alias.save(shared(store.path.parent / "library.json"), first.token)
    assert updated == store.load()
    os.link(store.path, store.path.parent / "hardlink.json")
    fails("unsupported_path", store.load)


def test_no_import_activation_or_optional_gui_dependency(tmp_path):
    fake_appdata = tmp_path / "absent-appdata"
    environment = dict(os.environ, APPDATA=str(fake_appdata), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([sys.executable, "-B", "-c",
        "import sys; import music_renamer_gui.naming_binding; "
        "assert not any(x.startswith('PySide6') for x in sys.modules)"],
        env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not fake_appdata.exists()


def test_encoding_failure_and_cancel_preserve_bytes(store):
    first = store.save(NamingBinding(), store.load())
    before = store.path.read_bytes()
    caught = fails("invalid_document", lambda: store.save(shared(store.path.parent / "\ud800.json"), first.token))
    assert isinstance(caught.cause, UnicodeError)
    fails("cancelled_before_commit", lambda: store.save(NamingBinding(), first.token, cancel=lambda: True))
    assert store.path.read_bytes() == before
    assert store.save(NamingBinding(), first.token, timeout=0) == store.load()


def _writer(path, token, start, ready, results, number):
    ready.set()
    if not start.wait(15):
        raise RuntimeError("Missing start signal")
    store = NamingBindingStore(path)
    try:
        result = store.save(shared(Path(path).parent / f"library-{number}.json"), token)
        results.put(("success", result.token.sha256))
    except NamingBindingError as error:
        results.put((error.code, None))


@pytest.mark.parametrize("creating", [True, False])
def test_real_two_process_creation_and_stale_cas(store, creating):
    token = store.load() if creating else store.save(NamingBinding(), store.load()).token
    ctx = mp.get_context("spawn")
    start, results = ctx.Event(), ctx.Queue()
    ready = [ctx.Event(), ctx.Event()]
    processes = [ctx.Process(target=_writer, args=(str(store.path), token, start, ready[i], results, i)) for i in range(2)]
    try:
        for process in processes:
            process.start()
        assert all(event.wait(15) for event in ready)
        start.set()
        outcomes = [results.get(timeout=20)[0] for _ in processes]
        assert sorted(outcomes) == sorted(["success", "already_exists" if creating else "stale_binding"])
        for process in processes:
            process.join(10)
            assert process.exitcode == 0
        assert store.load().binding.mode is NamingMode.SHARED
    finally:
        start.set()
        for process in processes:
            if process.is_alive():
                process.terminate()
            process.join(5)
        results.close()


def _owner(path, acquired, release):
    store = NamingBindingStore(path)
    api = store._files._windows()
    with store._files._location(api) as canonical, store._files._lock(api, canonical, 5, None):
        acquired.set()
        if not release.wait(15):
            raise RuntimeError("Missing release signal")


def test_real_lock_timeout_cancel_and_owner_crash(store):
    first = store.save(NamingBinding(), store.load())
    ctx = mp.get_context("spawn")
    acquired, release = ctx.Event(), ctx.Event()
    process = ctx.Process(target=_owner, args=(str(store.path), acquired, release))
    process.start()
    try:
        assert acquired.wait(15)
        fails("lock_timeout", lambda: store.save(NamingBinding(), first.token, timeout=0))
        # First cancellation check is before IO; second occurs at lock acquisition.
        checks = 0
        def cancel():
            nonlocal checks
            checks += 1
            return checks >= 2
        fails("cancelled_before_commit", lambda: store.save(NamingBinding(), first.token, cancel=cancel))
        process.terminate()
        process.join(10)
        assert not process.is_alive()
        assert store.save(NamingBinding(), first.token, timeout=1) == store.load()
    finally:
        if process.is_alive():
            release.set()
            process.terminate()
        process.join(5)

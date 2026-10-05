from __future__ import annotations

import json
from dataclasses import FrozenInstanceError

import pytest

from music_renamer_core import ArtistAliasRule, TitleCleanupRule, TitleCleanupRuleKind
from music_renamer_gui.settings import (
    ApplicationSettings,
    ApplicationSettingsError,
    ApplicationSettingsStore,
    ArtistAliasSettingsStore,
    ExtractionRuleConfig,
    load_startup_settings,
)


def document(config=None):
    return {
        "schema_version": 3,
        "artist_aliases": [{"source": "原始藝人", "target": "標準藝人"}],
        "title_cleanup_rules": [{"type": "remove_prefix", "text": "【公式】"}],
        "extraction_rules": config if config is not None else {
            "artist_quoted_title": False, "title_slash_artist": False,
        },
    }


@pytest.mark.parametrize("version", [1, 2])
def test_legacy_load_defaults_disabled_without_rewrite_then_save_v3(tmp_path, version):
    path = tmp_path / "settings.json"
    old = document()
    old["schema_version"] = version
    del old["extraction_rules"]
    if version == 1:
        del old["title_cleanup_rules"]
    original = json.dumps(old, ensure_ascii=False).encode("utf-8")
    path.write_bytes(original)
    store = ApplicationSettingsStore(path)
    settings = store.load()
    assert settings.extraction_rules == ExtractionRuleConfig()
    assert settings.artist_aliases == (ArtistAliasRule("原始藝人", "標準藝人"),)
    assert path.read_bytes() == original
    store.save(settings)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == 3
    assert saved["extraction_rules"] == document()["extraction_rules"]
    assert saved["artist_aliases"] == old["artist_aliases"]
    assert saved["title_cleanup_rules"] == old.get("title_cleanup_rules", [])


@pytest.mark.parametrize("quote,slash", [(False, False), (True, False), (False, True), (True, True)])
def test_v3_roundtrip_all_combinations_and_unicode(tmp_path, quote, slash):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(document({
        "artist_quoted_title": quote, "title_slash_artist": slash,
    }), ensure_ascii=False), encoding="utf-8")
    store = ApplicationSettingsStore(path)
    settings = store.load()
    assert settings.extraction_rules == ExtractionRuleConfig(quote, slash)
    store.save(settings)
    assert store.load() == settings
    assert "【公式】" in path.read_text(encoding="utf-8")
    assert not list(tmp_path.glob(".music-renamer-settings-*.tmp"))


@pytest.mark.parametrize("section", [
    [], "rules", False,
    {}, {"artist_quoted_title": True},
    {"artist_quoted_title": False, "title_slash_artist": False, "future": True},
    {"artist_quoted_title": 1, "title_slash_artist": False},
    {"artist_quoted_title": False, "title_slash_artist": 0},
    {"artist_quoted_title": "true", "title_slash_artist": False},
    {"artist_quoted_title": False, "title_slash_artist": None},
])
def test_invalid_v3_whole_reject_and_never_overwrite(tmp_path, section):
    path = tmp_path / "settings.json"
    data = document()
    data["extraction_rules"] = section
    original = json.dumps(data).encode()
    path.write_bytes(original)
    store = ApplicationSettingsStore(path)
    startup = load_startup_settings(store)
    assert startup.settings == ApplicationSettings()
    assert startup.warning.code == "invalid_settings_shape"
    for operation in (
        lambda: store.update_extraction_rules(ExtractionRuleConfig(True, True)),
        lambda: store.save(ApplicationSettings()),
        lambda: store.update_artist_aliases(()),
        lambda: store.update_title_cleanup_rules(()),
    ):
        with pytest.raises(ApplicationSettingsError):
            operation()
        assert path.read_bytes() == original
    assert not list(tmp_path.glob(".music-renamer-settings-*.tmp"))


@pytest.mark.parametrize("original", [b"{broken", b'{"schema_version":4}'])
def test_malformed_or_future_document_not_overwritten(tmp_path, original):
    path = tmp_path / "settings.json"
    path.write_bytes(original)
    store = ApplicationSettingsStore(path)
    with pytest.raises(ApplicationSettingsError):
        store.update_extraction_rules(ExtractionRuleConfig(True, False))
    with pytest.raises(ApplicationSettingsError):
        store.save(ApplicationSettings())
    assert path.read_bytes() == original


def test_updates_preserve_all_other_sections(tmp_path):
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    aliases = (ArtistAliasRule("原始", "標準"),)
    cleanup = (TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "【公式】"),)
    config = ExtractionRuleConfig(True, True)
    store.save(ApplicationSettings(aliases, cleanup))
    assert store.update_extraction_rules(config) == ApplicationSettings(aliases, cleanup, config)
    ArtistAliasSettingsStore(application_store=store).save(())
    assert store.load() == ApplicationSettings((), cleanup, config)
    store.update_title_cleanup_rules(())
    assert store.load() == ApplicationSettings((), (), config)


def test_failed_atomic_replace_preserves_file_and_cleans_temporary_file(tmp_path, monkeypatch):
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    store.save(ApplicationSettings())
    original = store.path.read_bytes()
    def fail(*args):
        raise PermissionError("save denied")
    monkeypatch.setattr("music_renamer_gui.settings.os.replace", fail)
    with pytest.raises(ApplicationSettingsError, match="save denied") as error:
        store.update_extraction_rules(ExtractionRuleConfig(True, False))
    assert error.value.code == "settings_write_failed"
    assert store.path.read_bytes() == original
    assert not list(tmp_path.glob(".music-renamer-settings-*.tmp"))


@pytest.mark.parametrize("value", [1, 0, "true", None])
def test_config_strict_bool(value):
    with pytest.raises(ValueError):
        ExtractionRuleConfig(value, False)
    with pytest.raises(ValueError):
        ExtractionRuleConfig(False, value)


def test_config_is_immutable_and_new_install_creates_nothing(tmp_path):
    config = ExtractionRuleConfig()
    with pytest.raises(FrozenInstanceError):
        config.artist_quoted_title = True
    path = tmp_path / "missing.json"
    assert ApplicationSettingsStore(path).load().extraction_rules == config
    assert not path.exists()


def test_invalid_typed_candidate_rejected_before_write(tmp_path):
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    with pytest.raises(ApplicationSettingsError):
        store.save(ApplicationSettings(extraction_rules={}))
    with pytest.raises(ApplicationSettingsError):
        store.update_extraction_rules({})
    assert not store.path.exists()

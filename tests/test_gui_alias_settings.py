from __future__ import annotations

import json
from pathlib import Path

import pytest

from music_renamer_core import ArtistAliasRule
from music_renamer_gui.settings import (
    SETTINGS_SCHEMA_VERSION,
    ArtistAliasSettingsError,
    ArtistAliasSettingsStore,
    default_settings_path,
    load_startup_aliases,
)


def test_default_path_uses_appdata_without_writing_repository(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))

    assert default_settings_path() == tmp_path / "Music Renamer" / "settings.json"


def test_missing_appdata_is_a_structured_path_error(monkeypatch) -> None:
    monkeypatch.delenv("APPDATA", raising=False)

    with pytest.raises(ArtistAliasSettingsError) as exc_info:
        default_settings_path()

    assert exc_info.value.code == "settings_path_unavailable"
    assert exc_info.value.path is None


def test_relative_appdata_is_rejected_instead_of_using_working_directory(
    monkeypatch,
) -> None:
    monkeypatch.setenv("APPDATA", "relative-appdata")

    with pytest.raises(ArtistAliasSettingsError) as exc_info:
        default_settings_path()

    assert exc_info.value.code == "settings_path_unavailable"


def test_missing_settings_file_loads_empty_rules(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"

    assert ArtistAliasSettingsStore(path).load() == ()
    assert not path.exists()


def test_valid_save_load_and_unicode_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "settings.json"
    rules = (
        ArtistAliasRule("GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"),
        ArtistAliasRule("トゲナシトゲアリ", "TOGENASHI TOGEARI"),
    )
    store = ArtistAliasSettingsStore(path)

    saved = store.save(rules)

    assert saved == rules
    assert path.is_file()
    assert store.load() == rules
    text = path.read_text(encoding="utf-8")
    assert "トゲナシトゲアリ" in text
    assert "\\u" not in text
    document = json.loads(text)
    assert document["schema_version"] == SETTINGS_SCHEMA_VERSION == 2
    assert document["artist_aliases"] == [
        {
            "source": "GIRLS BAND CRY Channel",
            "target": "TOGENASHI TOGEARI",
        },
        {
            "source": "トゲナシトゲアリ",
            "target": "TOGENASHI TOGEARI",
        },
    ]
    assert document["title_cleanup_rules"] == []


def test_serialization_is_deterministic(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    store = ArtistAliasSettingsStore(path)
    rules = (ArtistAliasRule("Source", "Target"),)

    store.save(rules)
    first = path.read_bytes()
    store.save(rules)

    assert path.read_bytes() == first


def test_malformed_json_is_not_treated_as_empty_or_overwritten(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"
    original = b"{broken"
    path.write_bytes(original)

    with pytest.raises(ArtistAliasSettingsError) as exc_info:
        ArtistAliasSettingsStore(path).load()

    assert exc_info.value.code == "malformed_json"
    assert path.read_bytes() == original


def test_unsupported_schema_version_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"schema_version": 3, "artist_aliases": []}),
        encoding="utf-8",
    )

    with pytest.raises(ArtistAliasSettingsError) as exc_info:
        ArtistAliasSettingsStore(path).load()

    assert exc_info.value.code == "unsupported_schema_version"


@pytest.mark.parametrize(
    "document",
    [
        [],
        {"schema_version": 1},
        {"schema_version": True, "artist_aliases": []},
        {"schema_version": 1, "artist_aliases": {}},
        {
            "schema_version": 1,
            "artist_aliases": [{"source": "A", "target": "B", "extra": 1}],
        },
        {
            "schema_version": 1,
            "artist_aliases": [{"source": 1, "target": "B"}],
        },
    ],
)
def test_invalid_json_shape_is_rejected(tmp_path: Path, document: object) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ArtistAliasSettingsError) as exc_info:
        ArtistAliasSettingsStore(path).load()

    assert exc_info.value.code == "invalid_settings_shape"


@pytest.mark.parametrize(
    "rules",
    [
        (
            ArtistAliasRule("A", "B"),
            ArtistAliasRule("A", "C"),
        ),
        (
            ArtistAliasRule("A", "B"),
            ArtistAliasRule("B", "C"),
        ),
        (
            ArtistAliasRule("A", "B"),
            ArtistAliasRule("B", "A"),
        ),
    ],
)
def test_invalid_aliases_are_not_loaded_partially(
    tmp_path: Path, rules: tuple[ArtistAliasRule, ...]
) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "artist_aliases": [
                    {"source": rule.source, "target": rule.target}
                    for rule in rules
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ArtistAliasSettingsError) as exc_info:
        ArtistAliasSettingsStore(path).load()

    assert exc_info.value.code == "invalid_aliases"


def test_save_validates_before_touching_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    original = b'{"existing": true}\n'
    path.write_bytes(original)

    with pytest.raises(ArtistAliasSettingsError) as exc_info:
        ArtistAliasSettingsStore(path).save(
            (
                ArtistAliasRule("A", "B"),
                ArtistAliasRule("B", "A"),
            )
        )

    assert exc_info.value.code == "invalid_aliases"
    assert path.read_bytes() == original


def test_replace_failure_preserves_existing_settings(
    monkeypatch, tmp_path: Path
) -> None:
    path = tmp_path / "settings.json"
    original = b'{"schema_version": 1, "artist_aliases": []}\n'
    path.write_bytes(original)
    store = ArtistAliasSettingsStore(path)

    def fail_replace(source, destination) -> None:
        raise PermissionError("replace denied")

    monkeypatch.setattr("music_renamer_gui.settings.os.replace", fail_replace)

    with pytest.raises(ArtistAliasSettingsError) as exc_info:
        store.save((ArtistAliasRule("A", "B"),))

    assert exc_info.value.code == "settings_write_failed"
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".music-renamer-settings-*.tmp"))


def test_startup_load_failure_returns_empty_rules_and_warning(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{bad", encoding="utf-8")

    result = load_startup_aliases(ArtistAliasSettingsStore(path))

    assert result.rules == ()
    assert result.warning is not None
    assert result.warning.code == "malformed_json"
    assert path.read_text(encoding="utf-8") == "{bad"

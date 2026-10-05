from __future__ import annotations

import json
from pathlib import Path

import pytest

from music_renamer_core import (
    ArtistAliasRule,
    TitleCleanupRule,
    TitleCleanupRuleKind,
)
from music_renamer_gui.alias_editor import ArtistAliasDialog
from music_renamer_gui.settings import (
    SETTINGS_SCHEMA_VERSION,
    ApplicationSettings,
    ApplicationSettingsError,
    ApplicationSettingsStore,
    ArtistAliasSettingsStore,
    load_startup_settings,
)


def prefix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


def write_document(path: Path, document: object) -> bytes:
    data = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()
    path.write_bytes(data)
    return data


def test_missing_file_loads_empty_application_settings_without_creating_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"

    assert ApplicationSettingsStore(path).load() == ApplicationSettings()
    assert not path.exists()


def test_schema_v1_load_preserves_aliases_and_does_not_rewrite_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"
    original = write_document(
        path,
        {
            "schema_version": 1,
            "artist_aliases": [{"source": "Raw", "target": "Canonical"}],
        },
    )

    settings = ApplicationSettingsStore(path).load()

    assert settings.artist_aliases == (ArtistAliasRule("Raw", "Canonical"),)
    assert settings.title_cleanup_rules == ()
    assert path.read_bytes() == original


def test_first_real_save_after_v1_load_writes_complete_schema_v3(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"
    write_document(
        path,
        {
            "schema_version": 1,
            "artist_aliases": [{"source": "Raw", "target": "Canonical"}],
        },
    )
    store = ApplicationSettingsStore(path)
    loaded = store.load()

    saved = store.save(loaded)
    document = json.loads(path.read_text(encoding="utf-8"))

    assert saved == loaded
    assert document == {
        "schema_version": SETTINGS_SCHEMA_VERSION,
        "artist_aliases": [{"source": "Raw", "target": "Canonical"}],
        "title_cleanup_rules": [],
        "extraction_rules": {
            "artist_quoted_title": False,
            "title_slash_artist": False,
        },
    }


@pytest.mark.parametrize(
    "settings",
    [
        ApplicationSettings(),
        ApplicationSettings(
            artist_aliases=(ArtistAliasRule("Raw", "Canonical"),)
        ),
        ApplicationSettings(title_cleanup_rules=(prefix("Official "),)),
        ApplicationSettings(
            artist_aliases=(ArtistAliasRule("Raw", "Canonical"),),
            title_cleanup_rules=(prefix("Official "), suffix(" ending")),
        ),
    ],
)
def test_current_schema_round_trips_empty_and_populated_sections(
    tmp_path: Path, settings: ApplicationSettings
) -> None:
    path = tmp_path / "settings.json"
    store = ApplicationSettingsStore(path)

    assert store.save(settings) == settings
    assert store.load() == settings
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 3


def test_unicode_and_title_rule_declaration_order_round_trip(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"
    rules = (
        prefix("【Official Music Video】"),
        suffix(" - アニメ「ガールズバンドクライ」"),
        prefix("トゲナシトゲアリ："),
    )
    settings = ApplicationSettings(
        artist_aliases=(ArtistAliasRule("トゲナシトゲアリ", "棘ナシ棘アリ"),),
        title_cleanup_rules=rules,
    )

    store = ApplicationSettingsStore(path)
    store.save(settings)

    assert store.load() == settings
    text = path.read_text(encoding="utf-8")
    assert "トゲナシトゲアリ" in text
    assert "\\u" not in text
    assert [
        item["text"]
        for item in json.loads(text)["title_cleanup_rules"]
    ] == [rule.text for rule in rules]


@pytest.mark.parametrize(
    ("document", "expected_code"),
    [
        ([], "invalid_settings_shape"),
        ({"schema_version": 2, "artist_aliases": []}, "invalid_settings_shape"),
        (
            {
                "schema_version": 2,
                "artist_aliases": [],
                "title_cleanup_rules": {},
            },
            "invalid_settings_shape",
        ),
        (
            {
                "schema_version": 2,
                "artist_aliases": [],
                "title_cleanup_rules": [{"type": "remove_prefix"}],
            },
            "invalid_settings_shape",
        ),
        (
            {
                "schema_version": 2,
                "artist_aliases": [],
                "title_cleanup_rules": [{"type": "replace", "text": "X"}],
            },
            "unknown_title_cleanup_rule_type",
        ),
        (
            {
                "schema_version": 7,
                "artist_aliases": [],
                "title_cleanup_rules": [],
            },
            "unsupported_schema_version",
        ),
    ],
)
def test_malformed_schema_v2_is_rejected_as_a_whole(
    tmp_path: Path, document: object, expected_code: str
) -> None:
    path = tmp_path / "settings.json"
    original = write_document(path, document)

    with pytest.raises(ApplicationSettingsError) as exc_info:
        ApplicationSettingsStore(path).load()

    assert exc_info.value.code == expected_code
    assert path.read_bytes() == original


def test_duplicate_title_rules_reject_entire_document_without_partial_apply(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"
    original = write_document(
        path,
        {
            "schema_version": 2,
            "artist_aliases": [{"source": "Raw", "target": "Canonical"}],
            "title_cleanup_rules": [
                {"type": "remove_prefix", "text": "Prefix"},
                {"type": "remove_prefix", "text": "Prefix"},
            ],
        },
    )

    result = load_startup_settings(ApplicationSettingsStore(path))

    assert result.settings == ApplicationSettings()
    assert result.warning is not None
    assert result.warning.code == "invalid_title_cleanup_rules"
    assert path.read_bytes() == original


def test_invalid_alias_section_rejects_valid_title_section_without_partial_apply(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"
    write_document(
        path,
        {
            "schema_version": 2,
            "artist_aliases": [
                {"source": "A", "target": "B"},
                {"source": "B", "target": "A"},
            ],
            "title_cleanup_rules": [
                {"type": "remove_prefix", "text": "Prefix"}
            ],
        },
    )

    result = load_startup_settings(ApplicationSettingsStore(path))

    assert result.settings == ApplicationSettings()
    assert result.warning is not None
    assert result.warning.code == "invalid_aliases"


def test_alias_adapter_and_dialog_save_preserve_title_cleanup_rules(
    qtbot, tmp_path: Path
) -> None:
    path = tmp_path / "settings.json"
    title_rules = (prefix("Official "), suffix(" ending"))
    application_store = ApplicationSettingsStore(path)
    application_store.save(
        ApplicationSettings(
            artist_aliases=(ArtistAliasRule("Old", "Canonical"),),
            title_cleanup_rules=title_rules,
        )
    )
    alias_store = ArtistAliasSettingsStore(application_store=application_store)
    new_aliases = (ArtistAliasRule("New", "Canonical"),)
    dialog = ArtistAliasDialog(new_aliases, alias_store)
    qtbot.addWidget(dialog)

    dialog.save()

    assert dialog.saved_rules == new_aliases
    assert application_store.load() == ApplicationSettings(
        artist_aliases=new_aliases,
        title_cleanup_rules=title_rules,
    )


def test_title_rule_update_preserves_artist_aliases(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    aliases = (ArtistAliasRule("Raw", "Canonical"),)
    store = ApplicationSettingsStore(path)
    store.save(ApplicationSettings(artist_aliases=aliases))
    title_rules = (prefix("Official "), suffix(" ending"))

    updated = store.update_title_cleanup_rules(title_rules)

    assert updated == ApplicationSettings(aliases, title_rules)
    assert store.load() == updated


def test_save_failure_preserves_original_and_cleans_temporary_file(
    monkeypatch, tmp_path: Path
) -> None:
    path = tmp_path / "settings.json"
    original = write_document(
        path,
        {
            "schema_version": 2,
            "artist_aliases": [],
            "title_cleanup_rules": [],
        },
    )
    store = ApplicationSettingsStore(path)

    def fail_replace(source, destination) -> None:
        raise PermissionError("replace denied")

    monkeypatch.setattr("music_renamer_gui.settings.os.replace", fail_replace)

    with pytest.raises(ApplicationSettingsError) as exc_info:
        store.save(ApplicationSettings(title_cleanup_rules=(prefix("Prefix"),)))

    assert exc_info.value.code == "settings_write_failed"
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".music-renamer-settings-*.tmp"))

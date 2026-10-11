from __future__ import annotations

from pathlib import Path

from music_renamer_core import (
    ArtistAliasRule,
    TitleCleanupRule,
    TitleCleanupRuleKind,
)
from music_renamer_gui import app
from music_renamer_gui.settings import (
    ApplicationSettings,
    ApplicationSettingsStore,
    ArtistAliasSettingsStore,
    ExtractionRuleConfig,
)


class FakeApplication:
    def __init__(self, arguments) -> None:
        self.arguments = arguments

    def setApplicationName(self, name: str) -> None:
        self.name = name

    def exec(self) -> int:
        return 0


class CapturingWindow:
    instances = []

    def __init__(
        self,
        controller,
        *,
        alias_settings,
        title_cleanup_settings,
        extraction_settings,
    ) -> None:
        self.controller = controller
        self.alias_settings = alias_settings
        self.title_cleanup_settings = title_cleanup_settings
        self.extraction_settings = extraction_settings
        self.shown = False
        self.instances.append(self)

    def show(self) -> None:
        self.shown = True

    def start_naming_startup(self) -> None:
        from music_renamer_gui.controller import NamingReadiness
        assert self.controller.naming_readiness is NamingReadiness.PENDING
        self.startup_requested = True


def _run_app(monkeypatch, appdata: Path) -> CapturingWindow:
    CapturingWindow.instances.clear()
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(app, "QApplication", FakeApplication)
    monkeypatch.setattr(app, "MainWindow", CapturingWindow)

    assert app.main(["music-renamer"]) == 0

    assert len(CapturingWindow.instances) == 1
    window = CapturingWindow.instances[0]
    assert window.shown
    return window


def test_application_startup_loads_valid_aliases(
    monkeypatch, tmp_path: Path
) -> None:
    path = tmp_path / "Music Renamer" / "settings.json"
    rules = (ArtistAliasRule("Raw", "Canonical"),)
    ArtistAliasSettingsStore(path).save(rules)

    window = _run_app(monkeypatch, tmp_path)

    assert window.controller.artist_alias_rules == rules
    assert window.controller.settings_warning_details is None
    assert window.alias_settings.path == path
    assert window.title_cleanup_settings.path == path
    assert window.extraction_settings.path == path


def test_application_startup_loads_complete_normalization_settings(
    monkeypatch, tmp_path: Path
) -> None:
    path = tmp_path / "Music Renamer" / "settings.json"
    settings = ApplicationSettings(
        artist_aliases=(ArtistAliasRule("Raw", "Canonical"),),
        title_cleanup_rules=(
            TitleCleanupRule(
                TitleCleanupRuleKind.REMOVE_PREFIX,
                "【Official Music Video】",
            ),
        ),
        extraction_rules=ExtractionRuleConfig(True, False),
    )
    ApplicationSettingsStore(path).save(settings)

    window = _run_app(monkeypatch, tmp_path)

    assert window.controller.artist_alias_rules == settings.artist_aliases
    assert window.controller.title_cleanup_rules == settings.title_cleanup_rules
    assert window.controller.extraction_rules == settings.extraction_rules
    assert window.extraction_settings is window.title_cleanup_settings
    assert window.controller.settings_warning_details is None


def test_application_startup_survives_malformed_alias_settings(
    monkeypatch, tmp_path: Path
) -> None:
    path = tmp_path / "Music Renamer" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")

    window = _run_app(monkeypatch, tmp_path)

    assert window.controller.artist_alias_rules == ()
    assert window.controller.title_cleanup_rules == ()
    assert window.controller.extraction_rules == ExtractionRuleConfig()
    assert "malformed_json" in window.controller.settings_warning_details
    assert "無法載入" in window.controller.batch_message
    assert path.read_text(encoding="utf-8") == "{broken"

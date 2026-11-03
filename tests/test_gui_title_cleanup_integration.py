"""Legacy settings round-trip retained for Extraction and import compatibility."""
from music_renamer_core import ArtistAliasRule, TitleCleanupRule, TitleCleanupRuleKind
from music_renamer_gui.settings import ApplicationSettings, ApplicationSettingsStore


def test_title_cleanup_save_preserves_aliases_in_real_application_store(tmp_path):
    aliases = (ArtistAliasRule("Raw", "Canonical"),)
    old = TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "Old")
    first = TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "New")
    second = TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, " ending")
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    store.save(ApplicationSettings(aliases, (old,)))
    store.update_title_cleanup_rules((second, first))
    assert store.load() == ApplicationSettings(aliases, (second, first))

"""Combined Manager draft edits: real validation/Session, controlled Store delivery."""

from dataclasses import replace
from threading import Thread

import pytest
from PySide6.QtTest import QSignalSpy

from music_renamer_core import (
    ArtistAliasNormalizer, ArtistAliasRule, TrackMetadata,
    TitleCleanupNormalizer, TitleCleanupRule, TitleCleanupRuleKind,
)
from music_renamer_core.naming_library import (
    NamingLibrary, NamingLibraryError, TemplateDefinition,
    parse_naming_library, serialize_naming_library,
)
from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary, MissingNamingLibrary
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_session import NamingSessionError, Outcome
from music_renamer_gui.template_manager import TemplateManagerHost
from test_gui_naming_foundation import Runner, foundation


def prefix(text):
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text):
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


ALIASES = (ArtistAliasRule("Cafe\u0301", "藝人"),)
CLEANUP = (prefix("【公式】 "), suffix(" (Live)"))


@pytest.fixture
def rules_host(qapp, tmp_path):
    runner = Runner()
    host = TemplateManagerHost(library_path=tmp_path / "library.json",
        binding_path=tmp_path / "binding.json", runner=runner, protected_template_ids=())
    library = NamingLibrary(revision=7,
        templates=(TemplateDefinition("custom.one", "One", "{title}"),
                   TemplateDefinition("custom.two", "Two", "【{artist}】 {title}")),
        default_template_id="custom.two",
        artist_aliases=(ArtistAliasRule("Old", "Original"),),
        title_cleanup_rules=(suffix(" ending"),))
    loaded = LoadedNamingLibrary(library, LibraryToken(tmp_path / "library.json", 7, "a" * 64))
    host.reload()
    runner.finish(loaded)
    yield host, runner, loaded
    assert host.session.state.pending is None
    runner.calls.clear()


@pytest.mark.parametrize("change", ["both", "alias", "cleanup", "clear", "same"])
def test_combined_update_preserves_complete_draft_and_original_base(rules_host, change):
    host, runner, loaded = rules_host
    host.edit("custom.one", "Unsaved", "『{title}』")
    before = host.session.state
    original = host.library
    aliases = (() if change == "clear" else ALIASES if change in ("both", "alias")
               else original.artist_aliases)
    cleanup = (() if change == "clear" else CLEANUP if change in ("both", "cleanup")
               else original.title_cleanup_rules)
    calls = len(runner.calls)
    spy = QSignalSpy(host.changed)
    host.update_rules(artist_aliases=aliases, title_cleanup_rules=cleanup)
    state = host.session.state
    assert host.library == replace(original, artist_aliases=aliases, title_cleanup_rules=cleanup)
    assert host.library.templates is original.templates
    assert host.library.default_template_id == "custom.two"
    assert host.library.revision == 7 and host.library.schema_version == 1
    assert state.library_draft.base_token is before.library_draft.base_token
    assert state.library_draft.path == before.library_draft.path
    assert state.draft_generation == before.draft_generation + 1
    assert state.binding_generation == before.binding_generation
    assert state.library is loaded and state.outcomes is before.outcomes
    assert spy.count() == 1 and len(runner.calls) == calls
    assert loaded.library.resolve_template("custom.one").display_name == "One"


@pytest.mark.parametrize("rules,code,issue", [
    ((ArtistAliasRule("A", "B"), ArtistAliasRule("A", "C")), "invalid_artist_aliases", "duplicate_source"),
    ((ArtistAliasRule("A", "A"),), "invalid_artist_aliases", "self_alias"),
    ((ArtistAliasRule("Café", "Cafe\u0301"),), "invalid_artist_aliases", "self_alias"),
    ((ArtistAliasRule("A", "B"), ArtistAliasRule("B", "C")), "invalid_artist_aliases", "alias_chain"),
    ((ArtistAliasRule("A", "B"), ArtistAliasRule("B", "A")), "invalid_artist_aliases", "alias_cycle"),
    ((ArtistAliasRule("", "B"),), "invalid_text", None),
    ((ArtistAliasRule("A", ""),), "invalid_text", None),
    ((ArtistAliasRule(" \t", "B"),), "invalid_text", None),
    ((ArtistAliasRule("A", " \t"),), "invalid_text", None),
])
def test_invalid_alias_does_not_apply_valid_cleanup(rules_host, rules, code, issue):
    host, runner, _ = rules_host
    host.edit("custom.one", "Keep draft", "draft {title}")
    state, calls = host.session.state, len(runner.calls)
    spy = QSignalSpy(host.changed)
    with pytest.raises(NamingLibraryError) as error:
        host.update_rules(artist_aliases=rules, title_cleanup_rules=CLEANUP)
    assert error.value.code == code
    if issue:
        assert issue in {item.code for item in error.value.issues}
    assert host.session.state is state
    assert spy.count() == 0 and len(runner.calls) == calls


@pytest.mark.parametrize("rules,issue", [
    ((prefix(""),), "empty_text"),
    ((suffix(" \t"),), "whitespace_text"),
    ((prefix("Café"), prefix("Cafe\u0301")), "duplicate_rule"),
])
def test_invalid_cleanup_does_not_apply_valid_alias(rules_host, rules, issue):
    host, runner, _ = rules_host
    state, calls = host.session.state, len(runner.calls)
    spy = QSignalSpy(host.changed)
    with pytest.raises(NamingLibraryError) as error:
        host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=rules)
    assert error.value.code == "invalid_title_cleanup_rules"
    assert issue in {item.code for item in error.value.issues}
    assert host.session.state is state  # includes no first draft on validation failure
    assert spy.count() == 0 and len(runner.calls) == calls


@pytest.mark.parametrize("field,value", [
    ("artist_aliases", []), ("artist_aliases", ("not a rule",)),
    ("title_cleanup_rules", []), ("title_cleanup_rules", (ArtistAliasRule("A", "B"),)),
    ("title_cleanup_rules", (TitleCleanupRule("remove_prefix", "X"),)),
])
def test_typed_immutable_tuple_boundary(rules_host, field, value):
    host, runner, _ = rules_host
    state, calls = host.session.state, len(runner.calls)
    arguments = dict(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    arguments[field] = value
    with pytest.raises(NamingLibraryError) as error:
        host.update_rules(**arguments)
    assert error.value.code == "invalid_type"
    assert host.session.state is state and len(runner.calls) == calls


def test_raw_unicode_order_duplicate_alias_and_cleanup_roundtrip(rules_host):
    host, _, _ = rules_host
    aliases = (ArtistAliasRule("Cafe\u0301", "藝人"), ArtistAliasRule("Café", "藝人"),
               ArtistAliasRule(" 日本語 ", " 名前 "))
    cleanup = (suffix(" end "), prefix(" Cafe\u0301 "), suffix(" Cafe\u0301 "))
    host.update_rules(artist_aliases=aliases, title_cleanup_rules=cleanup)
    restored = parse_naming_library(serialize_naming_library(host.library))
    assert restored.artist_aliases == aliases and restored.title_cleanup_rules == cleanup
    normalizer = ArtistAliasNormalizer(restored.artist_aliases)
    assert normalizer.resolve(TrackMetadata(artist="Café")).effective_metadata.artist == "藝人"
    assert normalizer.resolve(TrackMetadata(artist="CAFÉ")).effective_metadata.artist == "CAFÉ"
    assert normalizer.resolve(TrackMetadata(artist=" 日本語 ")).effective_metadata.artist == " 名前 "
    title = TrackMetadata(title=" Cafe\u0301 Song end ")
    assert TitleCleanupNormalizer(restored.title_cleanup_rules).resolve(title).effective_metadata.title == "Song"


def test_cleanup_order_remains_semantic_and_not_planning(rules_host):
    host, _, _ = rules_host
    cleanup = (prefix("A"), prefix("B"))
    host.update_rules(artist_aliases=(), title_cleanup_rules=cleanup)
    title = TrackMetadata(title="ABSong")
    assert TitleCleanupNormalizer(host.library.title_cleanup_rules).resolve(title).effective_metadata.title == "Song"
    host.update_rules(artist_aliases=(), title_cleanup_rules=cleanup[::-1])
    assert TitleCleanupNormalizer(host.library.title_cleanup_rules).resolve(title).effective_metadata.title == "BSong"
    # Valid rule admission is independent of whether a future song becomes empty.
    host.update_rules(artist_aliases=(), title_cleanup_rules=(prefix("ABSong"),))
    assert host.library.title_cleanup_rules == (prefix("ABSong"),)


@pytest.mark.parametrize("operation", ["save", "reload"])
def test_pending_rejects_without_draft_or_operation_changes(rules_host, operation):
    host, runner, loaded = rules_host
    host.edit("custom.one", "Draft", "draft {title}")
    getattr(host, operation)()
    state, calls = host.session.state, len(runner.calls)
    with pytest.raises(NamingSessionError, match="busy"):
        host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert host.session.state is state and len(runner.calls) == calls
    runner.finish(code="cancelled_before_commit") if operation == "save" else runner.finish(loaded)


def test_sealed_host_rejects_update(rules_host):
    host, runner, _ = rules_host
    assert commit_naming_close(host.close_preflight())
    state, calls = host.session.state, len(runner.calls)
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert host.session.state is state and len(runner.calls) == calls


def test_owner_thread_rejection_is_nonmutating(rules_host):
    host, runner, _ = rules_host
    state, calls, errors = host.session.state, len(runner.calls), []

    def foreign_thread():
        try:
            host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
        except NamingSessionError as error:
            errors.append(error.code)

    thread = Thread(target=foreign_thread)
    thread.start()
    thread.join(5)
    assert not thread.is_alive() and errors == ["wrong_thread"]
    assert host.session.state is state and len(runner.calls) == calls


def test_changed_observes_complete_state_and_reentrant_edit_is_not_overwritten(rules_host):
    host, runner, _ = rules_host
    before, calls, observations = host.session.state, len(runner.calls), []

    def changed():
        observations.append((host.library.artist_aliases, host.library.title_cleanup_rules))
        if len(observations) == 1:
            host.update_rules(artist_aliases=(), title_cleanup_rules=())

    host.changed.connect(changed)
    try:
        host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    finally:
        host.changed.disconnect(changed)
    assert observations == [(ALIASES, CLEANUP), ((), ())]
    assert host.library.artist_aliases == () and host.library.title_cleanup_rules == ()
    assert host.session.state.draft_generation == before.draft_generation + 2
    assert len(runner.calls) == calls


@pytest.mark.parametrize("code,outcome", [
    ("stale_save", Outcome.NOT_COMMITTED), ("commit_outcome_unknown", Outcome.UNKNOWN),
])
def test_unresolved_allows_draft_edit_but_not_save_or_rebase(rules_host, code, outcome):
    host, runner, loaded = rules_host
    host.edit("custom.one", "Draft", "draft {title}")
    host.save()
    result = runner.finish(code=code, outcome=outcome)
    before, calls = host.session.state, len(runner.calls)
    host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert host.session.state.library_draft.base_token is loaded.token
    assert host.session.state.reconciliations is before.reconciliations
    assert host.session.state.outcomes is before.outcomes and host.last_result is result
    state = host.session.state
    with pytest.raises(NamingSessionError, match="reconciliation_required"):
        host.save()
    assert host.session.state is state and len(runner.calls) == calls


def test_rules_edit_never_activates_or_dispatches_application_work(foundation):
    app, host, ar, mr, _, _ = foundation
    before = app.controller.__dict__.copy(), app.session.state, app.selection_observation
    calls = len(ar.calls), len(mr.calls)
    host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert (app.controller.__dict__, app.session.state, app.selection_observation) == before
    assert (len(ar.calls), len(mr.calls)) == calls


def test_close_reservation_blocks_reentrant_update_and_then_releases(foundation):
    app, host, _, runner, _, current = foundation
    checks = app.close_preflight(), host.close_preflight()
    state, calls, errors = host.session.state, len(runner.calls), []

    def ownership_check():
        with pytest.raises(NamingSessionError) as error:
            host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
        errors.append(error.value.code)
        return False  # veto rather than seal; normal admission must recover

    current[0] = ownership_check
    assert not commit_naming_close(*checks)
    current[0] = True
    assert errors and set(errors) == {"busy"}
    assert host.session.state is state and len(runner.calls) == calls
    host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert host.library.artist_aliases == ALIASES


def test_reload_keeps_old_base_for_rules_save_and_preserves_external_template(rules_host):
    host, runner, loaded = rules_host
    host.edit("custom.one", "Draft", "draft {title}")
    host.reload()
    external = loaded.library.edit_template("custom.two", template="external {title}")
    newer = LoadedNamingLibrary(replace(external, revision=8), LibraryToken(loaded.token.path, 8, "b" * 64))
    runner.finish(newer)
    host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert host.session.state.library_draft.base_token is loaded.token
    host.save()
    request = runner.calls[-1][0]
    assert request.expected is loaded.token and request.candidate.revision == 7
    assert request.candidate.resolve_template("custom.one").template == "draft {title}"
    runner.finish(code="stale_save")
    assert host.session.state.library is newer
    assert newer.library.resolve_template("custom.two").template == "external {title}"
    assert host.session.state.reconciliations


def test_first_rules_edit_save_and_reload_use_formal_session_lifecycle(rules_host):
    host, runner, loaded = rules_host
    before = host.session.state
    assert before.library_draft is None
    host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert host.session.state.draft_generation == before.draft_generation + 1
    assert host.session.state.library_draft.base_token is loaded.token
    candidate = host.library
    host.save()
    request = runner.calls[-1][0]
    assert request.candidate is candidate and request.expected is loaded.token
    committed = LoadedNamingLibrary(replace(candidate, revision=8),
        LibraryToken(loaded.token.path, 8, "c" * 64))
    result = runner.finish(committed)
    assert result.outcome is Outcome.COMMITTED and not host.dirty
    assert host.session.state.library_draft.base_token is committed.token
    assert host.library.artist_aliases == ALIASES and host.library.title_cleanup_rules == CLEANUP
    host.reload()
    runner.finish(committed)
    assert host.session.state.library is committed and not host.dirty


@pytest.mark.parametrize("missing", [False, True])
def test_requires_confirmed_loaded_library_without_initializing(qapp, tmp_path, missing):
    runner = Runner()
    host = TemplateManagerHost(library_path=tmp_path / "absent.json",
        binding_path=tmp_path / "binding.json", runner=runner)
    if missing:
        host.reload()
        runner.finish(MissingNamingLibrary(tmp_path / "absent.json"))
    state, calls = host.session.state, len(runner.calls)
    with pytest.raises(NamingSessionError, match="loaded_library_required"):
        host.update_rules(artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert host.session.state is state and len(runner.calls) == calls
    assert not (tmp_path / "absent.json").exists()
    runner.calls.clear()

"""Atomic cross-form Host candidates; no widgets or Store implementation doubles."""

from threading import Thread
from uuid import UUID

import pytest
from PySide6.QtTest import QSignalSpy

from music_renamer_core.naming_library import NamingLibraryError, parse_naming_library, serialize_naming_library
from music_renamer_core.naming_library_store import MissingNamingLibrary
from music_renamer_core.normalization import ArtistAliasRule
from music_renamer_gui.naming_close import commit_naming_close
from music_renamer_gui.naming_session import NamingSessionError, Outcome
from music_renamer_gui.template_manager import TemplateFormOperation, TemplateManagerHost
from test_gui_manager_rules_draft import ALIASES, CLEANUP, prefix, rules_host, suffix
from test_gui_naming_foundation import Runner, foundation


def arguments(operation):
    values = dict(template_operation=operation, artist_aliases=ALIASES,
                  title_cleanup_rules=CLEANUP)
    if operation is not TemplateFormOperation.UNCHANGED:
        values.update(template_id="custom.new" if operation is TemplateFormOperation.ADD else "custom.one",
                      name="新的名稱", template="『{artist}』 {title}")
    return values


@pytest.mark.parametrize("operation", list(TemplateFormOperation))
@pytest.mark.parametrize("dirty", [False, True])
def test_complete_candidate_single_mutation_and_original_base(rules_host, operation, dirty):
    host, runner, loaded = rules_host
    if dirty:
        host.edit("custom.two", "Unsaved other", "working {title}")
        host.update_rules(artist_aliases=(ArtistAliasRule("Old draft", "Target"),),
                          title_cleanup_rules=(suffix(" draft"),))
    before, library, calls = host.session.state, host.library, len(runner.calls)
    spy, observed = QSignalSpy(host.changed), []

    def changed():
        observed.append(host.library)

    host.changed.connect(changed)
    try:
        target = host.update_forms(**arguments(operation))
    finally:
        host.changed.disconnect(changed)
    after = host.session.state
    assert spy.count() == 1 and observed == [host.library]
    assert host.library.artist_aliases == ALIASES and host.library.title_cleanup_rules == CLEANUP
    assert host.library.resolve_template("custom.two") is library.resolve_template("custom.two")
    assert host.library.default_template_id == library.default_template_id == "custom.two"
    assert host.library.revision == library.revision == 7 and host.library.schema_version == 1
    assert after.library_draft.base_token is (before.library_draft.base_token if dirty else loaded.token)
    assert after.draft_generation == before.draft_generation + 1
    assert after.binding_generation == before.binding_generation
    assert after.library is loaded and after.outcomes is before.outcomes
    assert len(runner.calls) == calls and after.pending is None
    if operation is TemplateFormOperation.UNCHANGED:
        assert target is None and host.library.templates is library.templates
    else:
        assert target == arguments(operation)["template_id"]
        entry = host.library.resolve_template(target)
        assert (entry.display_name, entry.template) == ("新的名稱", "『{artist}』 {title}")
        assert len(host.library.templates) == len(library.templates) + (operation is TemplateFormOperation.ADD)
    assert loaded.library.resolve_template("custom.one").template == "{title}"


@pytest.mark.parametrize("operation", list(TemplateFormOperation))
@pytest.mark.parametrize("invalid", ["alias", "cleanup"])
def test_valid_template_invalid_rules_never_partially_apply(rules_host, operation, invalid):
    host, runner, _ = rules_host
    host.edit("custom.two", "Keep unsaved", "unsaved {title}")
    values = arguments(operation)
    if invalid == "alias":
        values["artist_aliases"] = (ArtistAliasRule("A", "B"), ArtistAliasRule("B", "A"))
    else:
        values["title_cleanup_rules"] = (prefix("Café"), prefix("Cafe\u0301"))
    before, result, calls = host.session.state, host.last_result, len(runner.calls)
    spy = QSignalSpy(host.changed)
    with pytest.raises(NamingLibraryError) as error:
        host.update_forms(**values)
    assert error.value.code == ("invalid_artist_aliases" if invalid == "alias" else "invalid_title_cleanup_rules")
    assert host.session.state is before and host.last_result is result
    assert spy.count() == 0 and len(runner.calls) == calls


@pytest.mark.parametrize("operation,changes,code", [
    (TemplateFormOperation.ADD, {"template_id": "custom.one"}, "duplicate_template_id"),
    (TemplateFormOperation.ADD, {"template_id": "builtin.fake"}, "protected_template"),
    (TemplateFormOperation.ADD, {"template_id": "bad id"}, "invalid_template_id"),
    (TemplateFormOperation.ADD, {"template_id": ""}, "invalid_template_id"),
    (TemplateFormOperation.ADD, {"name": "Two"}, "duplicate_template_name"),
    (TemplateFormOperation.ADD, {"name": "Music Renamer"}, "duplicate_template_name"),
    (TemplateFormOperation.ADD, {"template": "{unknown}"}, "invalid_template"),
    (TemplateFormOperation.ADD, {"name": " \t"}, "invalid_text"),
    (TemplateFormOperation.ADD, {"template": None}, "invalid_type"),
    (TemplateFormOperation.EDIT, {"template_id": "builtin.music-renamer"}, "protected_template"),
    (TemplateFormOperation.EDIT, {"template_id": "custom.absent"}, "missing_template"),
    (TemplateFormOperation.EDIT, {"template_id": None}, "invalid_template_id"),
    (TemplateFormOperation.EDIT, {"name": None}, "invalid_text"),
    (TemplateFormOperation.EDIT, {"template": None}, "invalid_type"),
    (TemplateFormOperation.EDIT, {"name": "Two"}, "duplicate_template_name"),
    (TemplateFormOperation.EDIT, {"template": "{title"}, "invalid_template"),
])
def test_invalid_template_valid_rules_preserve_state(rules_host, operation, changes, code):
    host, runner, _ = rules_host
    host.edit("custom.one", "Unsaved", "draft {title}")
    values = arguments(operation)
    values.update(changes)
    before, calls = host.session.state, len(runner.calls)
    spy = QSignalSpy(host.changed)
    with pytest.raises(NamingLibraryError) as error:
        host.update_forms(**values)
    assert error.value.code == code
    assert host.session.state is before and spy.count() == 0
    assert len(runner.calls) == calls


@pytest.mark.parametrize("operation", [None, "add", "unchanged", 1])
def test_operation_requires_explicit_enum(rules_host, operation):
    host, runner, _ = rules_host
    before, calls = host.session.state, len(runner.calls)
    with pytest.raises(NamingSessionError, match="invalid_template_operation"):
        host.update_forms(template_operation=operation, artist_aliases=ALIASES, title_cleanup_rules=CLEANUP)
    assert host.session.state is before and len(runner.calls) == calls


@pytest.mark.parametrize("field,value", [("template_id", "custom.one"), ("name", "Name"), ("template", "{title}")])
def test_unchanged_does_not_silently_ignore_template_fields(rules_host, field, value):
    host, _, _ = rules_host
    values = arguments(TemplateFormOperation.UNCHANGED)
    values[field] = value
    before = host.session.state
    with pytest.raises(NamingSessionError, match="unexpected_template_fields"):
        host.update_forms(**values)
    assert host.session.state is before


@pytest.mark.parametrize("field", ["artist_aliases", "title_cleanup_rules"])
def test_mutable_rule_inputs_rejected_without_applying_template(rules_host, field):
    host, _, _ = rules_host
    before = host.session.state
    values = arguments(TemplateFormOperation.ADD)
    values[field] = list(values[field])
    with pytest.raises(NamingLibraryError) as error:
        host.update_forms(**values)
    assert error.value.code == "invalid_type" and host.session.state is before


def test_add_generated_ids_and_no_silent_id_replacement(rules_host):
    host, _, _ = rules_host
    values = arguments(TemplateFormOperation.ADD)
    values.pop("template_id")
    first = host.update_forms(**values)
    assert first.startswith("custom.") and UUID(hex=first[7:]).version == 4
    values["name"] = "另一個範本"
    second = host.update_forms(**values)
    assert first != second
    assert host.library.resolve_template(first).id == first
    assert host.library.resolve_template(second).id == second


def test_raw_text_order_and_serialization_preserved(rules_host):
    host, _, _ = rules_host
    aliases = (ArtistAliasRule("Cafe\u0301", "日文"), ArtistAliasRule("Café", "日文"),
               ArtistAliasRule(" RAW ", " 藝人 "))
    cleanup = (suffix(" 尾端 "), prefix(" Cafe\u0301 "), suffix(" Cafe\u0301 "))
    host.update_forms(template_operation=TemplateFormOperation.EDIT,
        template_id="custom.one", name=" Cafe\u0301 ", template="  【{artist}】 {title}  ",
        artist_aliases=aliases, title_cleanup_rules=cleanup)
    restored = parse_naming_library(serialize_naming_library(host.library))
    assert restored.artist_aliases == aliases and restored.title_cleanup_rules == cleanup
    assert restored.resolve_template("custom.one").display_name == " Cafe\u0301 "
    assert restored.resolve_template("custom.one").template == "  【{artist}】 {title}  "


def test_reentrant_observer_sees_complete_candidates_without_outer_overwrite(rules_host):
    host, runner, _ = rules_host
    before, calls, seen = host.session.state, len(runner.calls), []

    def changed():
        library = host.library
        seen.append((library.resolve_template("custom.one").template,
                     library.artist_aliases, library.title_cleanup_rules))
        if len(seen) == 1:
            values = arguments(TemplateFormOperation.EDIT)
            values.update(name="Reentrant", template="newer {title}", artist_aliases=(), title_cleanup_rules=())
            host.update_forms(**values)

    host.changed.connect(changed)
    try:
        affected_id = host.update_forms(**arguments(TemplateFormOperation.EDIT))
    finally:
        host.changed.disconnect(changed)
    assert affected_id == "custom.one"
    assert seen == [("『{artist}』 {title}", ALIASES, CLEANUP), ("newer {title}", (), ())]
    assert host.library.resolve_template("custom.one").display_name == "Reentrant"
    assert host.session.state.draft_generation == before.draft_generation + 2
    assert len(runner.calls) == calls


def test_changed_observer_save_owns_complete_candidate_and_pending(rules_host):
    host, runner, loaded = rules_host
    before, calls = host.session.state, len(runner.calls)

    def changed():
        host.changed.disconnect(changed)
        host.save()

    host.changed.connect(changed)
    host.update_forms(**arguments(TemplateFormOperation.ADD))
    request = runner.calls[-1][0]
    assert host.session.state.pending is request and len(runner.calls) == calls + 1
    assert request.candidate.resolve_template("custom.new").template == "『{artist}』 {title}"
    assert request.candidate.artist_aliases == ALIASES and request.candidate.title_cleanup_rules == CLEANUP
    assert request.expected is loaded.token
    assert host.session.state.draft_generation == before.draft_generation + 1
    runner.finish(code="cancelled_before_commit")
    assert host.last_result.failure.code == "cancelled_before_commit" and host.dirty


@pytest.mark.parametrize("operation", ["save", "reload"])
def test_pending_denial_never_changes_draft(rules_host, operation):
    host, runner, loaded = rules_host
    host.edit("custom.one", "Draft", "draft {title}")
    getattr(host, operation)()
    before, result, calls = host.session.state, host.last_result, len(runner.calls)
    with pytest.raises(NamingSessionError, match="busy"):
        host.update_forms(**arguments(TemplateFormOperation.EDIT))
    assert host.session.state is before and host.last_result is result
    assert len(runner.calls) == calls
    runner.finish(code="cancelled_before_commit") if operation == "save" else runner.finish(loaded)


def test_sealed_denial(rules_host):
    host, runner, _ = rules_host
    assert commit_naming_close(host.close_preflight())
    before, calls = host.session.state, len(runner.calls)
    with pytest.raises(NamingSessionError, match="owner_unavailable"):
        host.update_forms(**arguments(TemplateFormOperation.ADD))
    assert host.session.state is before and len(runner.calls) == calls


def test_foreign_thread_rejected_before_mutation_or_notification(rules_host):
    host, runner, _ = rules_host
    before, calls, errors = host.session.state, len(runner.calls), []
    spy = QSignalSpy(host.changed)

    def foreign():
        try:
            host.update_forms(**arguments(TemplateFormOperation.EDIT))
        except NamingSessionError as error:
            errors.append(error.code)

    thread = Thread(target=foreign)
    thread.start()
    thread.join(5)
    assert not thread.is_alive() and errors == ["wrong_thread"]
    assert host.session.state is before and len(runner.calls) == calls and spy.count() == 0


def test_reservation_reentrant_denial_and_veto_release(foundation):
    app, host, _, runner, _, current = foundation
    checks = app.close_preflight(), host.close_preflight()
    before, calls, errors = host.session.state, len(runner.calls), []

    def ownership():
        with pytest.raises(NamingSessionError) as error:
            host.update_forms(**arguments(TemplateFormOperation.EDIT))
        errors.append(error.value.code)
        return False

    current[0] = ownership
    assert not commit_naming_close(*checks)
    current[0] = True
    assert errors and set(errors) == {"busy"}
    assert host.session.state is before and len(runner.calls) == calls
    host.update_forms(**arguments(TemplateFormOperation.EDIT))
    assert host.library.artist_aliases == ALIASES


@pytest.mark.parametrize("code,outcome", [("stale_save", Outcome.NOT_COMMITTED),
    ("commit_outcome_unknown", Outcome.UNKNOWN)])
def test_unresolved_preserved_and_save_still_blocked(rules_host, code, outcome):
    host, runner, loaded = rules_host
    host.edit("custom.one", "Old draft", "draft {title}")
    host.save()
    result = runner.finish(code=code, outcome=outcome)
    before, calls = host.session.state, len(runner.calls)
    host.update_forms(**arguments(TemplateFormOperation.EDIT))
    assert host.session.state.outcomes is before.outcomes and host.last_result is result
    assert host.session.state.reconciliations is before.reconciliations
    assert host.session.state.library_draft.base_token is loaded.token
    state = host.session.state
    with pytest.raises(NamingSessionError, match="reconciliation_required"):
        host.save()
    assert host.session.state is state and len(runner.calls) == calls


def test_combined_edit_does_not_touch_application_or_dispatch_io(foundation):
    app, host, ar, mr, _, _ = foundation
    before = app.controller.__dict__.copy(), app.session.state, app.selection_observation
    calls = len(ar.calls), len(mr.calls)
    host.update_forms(**arguments(TemplateFormOperation.EDIT))
    assert (app.controller.__dict__, app.session.state, app.selection_observation) == before
    assert (len(ar.calls), len(mr.calls)) == calls


@pytest.mark.parametrize("missing", [False, True])
def test_loaded_library_required_no_initialization(qapp, tmp_path, missing):
    runner = Runner()
    host = TemplateManagerHost(library_path=tmp_path / "missing.json",
        binding_path=tmp_path / "binding.json", runner=runner)
    if missing:
        host.reload()
        runner.finish(MissingNamingLibrary(tmp_path / "missing.json"))
    before, calls = host.session.state, len(runner.calls)
    with pytest.raises(NamingSessionError, match="loaded_library_required"):
        host.update_forms(**arguments(TemplateFormOperation.ADD))
    assert host.session.state is before and len(runner.calls) == calls
    runner.calls.clear()

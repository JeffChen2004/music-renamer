"""Pure Controller activation and readiness; no Store or media IO."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from music_renamer_core import (
    ArtistAliasRule, ExecutionResult, PreflightResult, RenamePlan, RenamePlanItem,
    RenameStatus, TitleCleanupRule, TitleCleanupRuleKind, TransactionOutcome,
    UndoOutcome, UndoResult,
)
from music_renamer_core.naming_library import NamingLibrary, TemplateDefinition
from music_renamer_core.naming_library_store import LibraryToken, LoadedNamingLibrary
from music_renamer_gui.controller import (
    ApplicationController, BusyTask, NamingActivationError,
    NamingReadiness, PreflightDisposition,
)
from music_renamer_gui.settings import ExtractionRuleConfig
from music_renamer_gui.workers import (
    ExecutionWorkerResult, PreflightWorkerResult, ScanResult, UndoWorkerResult,
)


def snapshot(tmp_path, *, template="{title}", aliases=(), cleanup=(), extraction=None, revision=0):
    path = tmp_path / "library.json"
    library = NamingLibrary(revision=revision, templates=(TemplateDefinition("custom.one", "One", template),),
                            artist_aliases=aliases, title_cleanup_rules=cleanup)
    return LoadedNamingLibrary(replace(library, default_template_id="custom.one"),
                               LibraryToken(path, revision, "b" * 64))


def plan(tmp_path):
    return RenamePlan((RenamePlanItem(source_path=tmp_path / "a.opus",
        destination_path=tmp_path / "b.opus", metadata=None, status=RenameStatus.READY),))


def install(controller, tmp_path):
    controller.select_folder(tmp_path)
    p = plan(tmp_path)
    assert controller.accept_plan(p, revision=controller.input_revision,
                                  naming_generation=controller.naming_generation)
    return p


def checked(request):
    return PreflightWorkerResult(request.task_id, request.revision, request.plan.plan_id,
        PreflightResult(request.plan.plan_id, datetime.now(timezone.utc), ()))


def execution(p):
    now = datetime.now(timezone.utc)
    return ExecutionResult(uuid4(), p.plan_id, now, now, TransactionOutcome.SUCCEEDED, ())


def test_snapshot_committed_sources_and_immutability(tmp_path):
    s = snapshot(tmp_path, aliases=(ArtistAliasRule("Raw", "Effective"),),
                 cleanup=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, " Intro "),),
                 extraction=ExtractionRuleConfig(True, False))
    c = ApplicationController(extraction_rules=ExtractionRuleConfig(True, False))
    assert c.apply_catalog_configuration(s)
    assert c.template_text == "{title}"
    assert c.artist_alias_rules == s.library.artist_aliases
    assert c.title_cleanup_rules == s.library.title_cleanup_rules
    assert c.extraction_rules == ExtractionRuleConfig(True, False)
    assert c.catalog_configuration is s and c.naming_readiness is NamingReadiness.CATALOG_READY
    with pytest.raises(FrozenInstanceError):
        s.token = None
    with pytest.raises(FrozenInstanceError):
        s.library.templates[0].template = "{album}"


@pytest.mark.parametrize("change", ["template", "alias", "cleanup", "all"])
def test_activation_one_revision_and_preserves_undo(tmp_path, change):
    c = ApplicationController()
    p = install(c, tmp_path)
    e = execution(p)
    c.record_execution_result(e)
    c.latest_preflight = checked(c.begin_preflight()).preflight_result
    c.cancel_preflight_confirmation(c._active_preflight_id)
    rev = c.input_revision
    s = snapshot(tmp_path,
        template="{title}" if change in ("template", "all") else c.template_text,
        aliases=(ArtistAliasRule("Raw", "Artist"),) if change in ("alias", "all") else (),
        cleanup=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, " x"),) if change in ("cleanup", "all") else (),
        extraction=ExtractionRuleConfig(True, False) if change in ("extraction", "all") else None)
    assert c.apply_catalog_configuration(s)
    assert c.input_revision == rev + 1 and c.naming_generation == 1
    assert c.active_plan is None and c.plan_revision is None and c.latest_preflight is None
    assert c.undoable_execution is e and c.derive_ui_state().undo_enabled


def test_identical_values_and_source_only_changes(tmp_path):
    c = ApplicationController()
    s = snapshot(tmp_path, template=c.template_text)
    assert not c.apply_catalog_configuration(s) and c.input_revision == 0
    p = install(c, tmp_path)
    generation = c.naming_generation
    assert not c.apply_catalog_configuration(s)
    assert c.active_plan is p and c.naming_generation == generation
    updated = replace(s, token=replace(s.token, sha256="c" * 64))
    revision = c.input_revision
    assert not c.apply_catalog_configuration(updated)
    assert c.input_revision == revision and c.naming_generation == generation + 1
    assert c.active_plan is None
    assert not c.accept_plan(p, revision=revision, naming_generation=generation)
    assert not c.accept_plan(p, revision=revision)  # Untagged old plan is not blessed.


@pytest.mark.parametrize("busy", list(BusyTask)[1:])
def test_busy_activation_zero_partial_mutation(tmp_path, busy):
    c = ApplicationController()
    install(c, tmp_path)
    c.set_busy_task(busy)
    before = dict(vars(c))
    with pytest.raises(NamingActivationError, match="media_busy"):
        c.apply_catalog_configuration(snapshot(tmp_path))
    assert vars(c) == before


@pytest.mark.parametrize("state", [NamingReadiness.PENDING, NamingReadiness.BLOCKED])
def test_gate_all_formal_entrypoints_and_undo(tmp_path, state):
    c = ApplicationController()
    p = install(c, tmp_path)
    c.record_execution_result(execution(p))
    request = c.begin_preflight()
    assert c.finish_preflight(checked(request)) is PreflightDisposition.READY
    c.set_naming_readiness(state, error="source unavailable" if state is NamingReadiness.BLOCKED else None)
    assert c.template_validation.is_valid
    assert c.begin_execution(request.task_id, allow_warnings=False) is None
    assert c.cancel_preflight_confirmation(request.task_id)
    assert c.begin_scan() is None and c.begin_preflight() is None
    assert not c.accept_plan(p, revision=c.input_revision, naming_generation=c.naming_generation)
    assert c.derive_ui_state().undo_enabled and c.begin_undo() is not None


@pytest.mark.parametrize("task", ["scan", "preflight"])
def test_gate_reopen_does_not_accept_same_revision_old_result(tmp_path, task):
    c = ApplicationController()
    p = install(c, tmp_path)
    request = c.begin_scan() if task == "scan" else c.begin_preflight()
    revision = c.input_revision
    c.set_naming_readiness(NamingReadiness.PENDING)
    c.set_naming_readiness(NamingReadiness.WORKING_READY)
    assert c.input_revision == revision
    if task == "scan":
        assert not c.finish_scan(ScanResult(request.task_id, request.revision, (tmp_path / "a.opus",), p))
    else:
        assert c.finish_preflight(checked(request)) is PreflightDisposition.STALE
    assert c.busy_task is BusyTask.NONE and c.active_plan is None and c.latest_preflight is None
    assert not c.derive_ui_state().rename_enabled


@pytest.mark.parametrize("task", ["rename", "undo"])
def test_gate_does_not_drop_inflight_mutation_terminal(tmp_path, task):
    c = ApplicationController()
    p = install(c, tmp_path)
    e = execution(p)
    if task == "rename":
        pre = c.begin_preflight()
        c.finish_preflight(checked(pre))
        request = c.begin_execution(pre.task_id, allow_warnings=False)
    else:
        c.record_execution_result(e)
        request = c.begin_undo()
    c.set_naming_readiness(NamingReadiness.BLOCKED, error="missing library")
    if task == "rename":
        assert request.plan is p
        assert c.finish_execution(ExecutionWorkerResult(request.task_id, request.revision, p.plan_id, e))
        assert c.undoable_execution is e and c.latest_execution is e
    else:
        now = datetime.now(timezone.utc)
        u = UndoResult(uuid4(), e.transaction_id, now, now, UndoOutcome.SUCCEEDED, ())
        assert c.finish_undo(UndoWorkerResult(request.task_id, request.revision, e.transaction_id, u))
        assert c.latest_undo is u
    assert c.busy_task is BusyTask.NONE and c.begin_scan() is None


def test_working_and_explicit_pending_startup_no_io(tmp_path, monkeypatch):
    import music_renamer_core.naming_library_store as store
    def forbidden(*args, **kwargs):
        raise AssertionError("Store IO or mutation forbidden")
    monkeypatch.setattr(store.NamingLibraryStore, "load", forbidden)
    monkeypatch.setattr(store.NamingLibraryStore, "save", forbidden)
    from music_renamer_core import RenameExecutor, UndoExecutor
    monkeypatch.setattr(RenameExecutor, "execute", forbidden)
    monkeypatch.setattr(UndoExecutor, "undo", forbidden)
    c = ApplicationController(naming_readiness=NamingReadiness.PENDING)
    c.select_folder(tmp_path)
    assert c.begin_scan() is None
    c.set_naming_readiness(NamingReadiness.WORKING_READY)
    request = c.begin_scan()
    assert request is not None and request.template_text == "{artist} - {title}"
    original = request.normalization
    c.set_naming_readiness(NamingReadiness.BLOCKED, error="IO unavailable")
    assert request.normalization is original and request.revision == c.input_revision
    assert not c.finish_scan(ScanResult(request.task_id, request.revision, (), plan(tmp_path)))
    c.apply_catalog_configuration(snapshot(tmp_path))
    assert c.begin_scan() is not None


def test_active_scan_snapshot_survives_rejected_apply(tmp_path):
    c = ApplicationController()
    c.select_folder(tmp_path)
    request = c.begin_scan()
    before = dict(vars(c))
    with pytest.raises(NamingActivationError, match="media_busy"):
        c.apply_catalog_configuration(snapshot(tmp_path, extraction=ExtractionRuleConfig(True, True)))
    assert vars(c) == before
    assert request.template_text == "{artist} - {title}"
    assert request.normalization.artist_alias_rules == ()
    assert request.normalization.title_cleanup_rules == ()
    assert request.normalization.extraction_rules == ExtractionRuleConfig()


def test_readiness_validation_and_no_implicit_catalog(tmp_path):
    c = ApplicationController()
    before = dict(vars(c))
    with pytest.raises(NamingActivationError):
        c.set_naming_readiness(NamingReadiness.CATALOG_READY)
    with pytest.raises(NamingActivationError):
        c.set_naming_readiness(NamingReadiness.PENDING, error="bad")
    assert vars(c) == before
    assert not c.set_naming_readiness(NamingReadiness.WORKING_READY)

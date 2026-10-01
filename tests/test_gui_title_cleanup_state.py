from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from music_renamer_core import (
    ArtistAliasRule,
    ExecutionResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TitleCleanupRuleSetError,
    TransactionOutcome,
)
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.settings import (
    ApplicationSettings,
    ApplicationSettingsError,
    ApplicationSettingsStore,
)
from music_renamer_gui.workers import ScanResult


def prefix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


def ready_plan(directory: Path) -> RenamePlan:
    return RenamePlan(
        (
            RenamePlanItem(
                source_path=directory / "source.opus",
                destination_path=directory / "target.opus",
                metadata=None,
                status=RenameStatus.READY,
            ),
        )
    )


def successful_execution(plan: RenamePlan) -> ExecutionResult:
    now = datetime.now(timezone.utc)
    return ExecutionResult(
        uuid4(),
        plan.plan_id,
        now,
        now,
        TransactionOutcome.SUCCEEDED,
        (),
    )


def test_application_settings_initialize_both_controller_rule_sets() -> None:
    settings = ApplicationSettings(
        artist_aliases=(ArtistAliasRule("Raw", "Canonical"),),
        title_cleanup_rules=(prefix("Official "), suffix(" ending")),
    )

    controller = ApplicationController(application_settings=settings)

    assert controller.artist_alias_rules == settings.artist_aliases
    assert controller.title_cleanup_rules == settings.title_cleanup_rules
    assert isinstance(controller.title_cleanup_rules, tuple)
    assert controller.input_revision == 0


def test_changed_title_rules_increment_revision_and_invalidate_plan(
    tmp_path: Path,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = ready_plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)

    changed = controller.set_title_cleanup_rules((prefix("Official "),))

    assert changed
    assert controller.input_revision == 2
    assert controller.active_plan is None
    assert controller.plan_revision is None
    assert controller.preview_summary == "尚無預覽"
    assert not controller.derive_ui_state().rename_enabled


def test_identical_title_rules_preserve_revision_and_preview(tmp_path: Path) -> None:
    rules = (prefix("Official "),)
    controller = ApplicationController(title_cleanup_rules=rules)
    controller.select_folder(tmp_path)
    plan = ready_plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    revision = controller.input_revision

    changed = controller.set_title_cleanup_rules(rules)

    assert not changed
    assert controller.input_revision == revision
    assert controller.active_plan is plan
    assert controller.plan_revision == revision


def test_invalid_title_rules_are_rejected_without_changing_state() -> None:
    initial = (prefix("Official "),)
    controller = ApplicationController(title_cleanup_rules=initial)

    with pytest.raises(TitleCleanupRuleSetError):
        controller.set_title_cleanup_rules((prefix(""),))

    assert controller.title_cleanup_rules == initial
    assert controller.input_revision == 0


def test_title_rule_change_preserves_execution_undo_slot_and_executor(
    tmp_path: Path,
) -> None:
    controller = ApplicationController()
    plan = ready_plan(tmp_path)
    execution = successful_execution(plan)
    controller.record_execution_result(execution)
    undo_executor = controller.undo_executor

    controller.set_title_cleanup_rules((prefix("Official "),))

    assert controller.latest_execution is execution
    assert controller.undoable_execution is execution
    assert controller.undo_executor is undo_executor
    assert controller.derive_ui_state().undo_enabled


def test_alias_and_title_updates_preserve_each_other() -> None:
    aliases = (ArtistAliasRule("Raw", "Canonical"),)
    title_rules = (prefix("Official "),)
    controller = ApplicationController()

    controller.set_artist_alias_rules(aliases)
    controller.set_title_cleanup_rules(title_rules)

    assert controller.artist_alias_rules == aliases
    assert controller.title_cleanup_rules == title_rules
    controller.set_artist_alias_rules((ArtistAliasRule("Other", "Canonical"),))
    assert controller.title_cleanup_rules == title_rules
    controller.set_title_cleanup_rules((suffix(" ending"),))
    assert controller.artist_alias_rules == (
        ArtistAliasRule("Other", "Canonical"),
    )


def test_scan_request_captures_immutable_normalization_snapshot(
    tmp_path: Path,
) -> None:
    aliases = (ArtistAliasRule("Raw", "Canonical"),)
    original_title_rules = (prefix("Official "),)
    controller = ApplicationController(
        artist_alias_rules=aliases,
        title_cleanup_rules=original_title_rules,
    )
    controller.select_folder(tmp_path)

    request = controller.begin_scan()
    assert request is not None
    controller.set_title_cleanup_rules((suffix(" ending"),))

    assert request.artist_alias_rules == aliases
    assert request.title_cleanup_rules == original_title_rules
    assert request.normalization.artist_alias_rules == aliases
    assert request.normalization.title_cleanup_rules == original_title_rules
    assert isinstance(request.artist_alias_rules, tuple)
    assert isinstance(request.title_cleanup_rules, tuple)


def test_stale_scan_is_rejected_after_title_rule_change(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None

    controller.set_title_cleanup_rules((prefix("Official "),))
    accepted = controller.finish_scan(
        ScanResult(request.task_id, request.revision, (), RenamePlan(()))
    )

    assert not accepted
    assert controller.active_plan is None
    assert controller.busy_task is BusyTask.NONE


def test_settings_save_failure_does_not_change_controller_effective_state(
    monkeypatch, tmp_path: Path
) -> None:
    initial = (prefix("Initial "),)
    controller = ApplicationController(title_cleanup_rules=initial)
    store = ApplicationSettingsStore(tmp_path / "settings.json")
    store.save(ApplicationSettings(title_cleanup_rules=initial))

    def fail_replace(source, destination) -> None:
        raise PermissionError("replace denied")

    monkeypatch.setattr("music_renamer_gui.settings.os.replace", fail_replace)

    with pytest.raises(ApplicationSettingsError):
        store.update_title_cleanup_rules((prefix("Changed "),))

    assert controller.title_cleanup_rules == initial
    assert controller.input_revision == 0

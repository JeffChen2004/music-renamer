from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from music_renamer_core import (
    ArtistAliasRule,
    ArtistAliasRuleSetError,
    ExecutionResult,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TransactionOutcome,
)
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.workers import ScanResult


def _ready_plan(directory: Path) -> RenamePlan:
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


def _successful_execution(plan: RenamePlan) -> ExecutionResult:
    now = datetime.now(timezone.utc)
    return ExecutionResult(
        uuid4(),
        plan.plan_id,
        now,
        now,
        TransactionOutcome.SUCCEEDED,
        (),
    )


def test_startup_aliases_are_immutable_controller_state() -> None:
    rules = (ArtistAliasRule("Raw", "Canonical"),)
    controller = ApplicationController(artist_alias_rules=rules)

    assert controller.artist_alias_rules == rules
    assert isinstance(controller.artist_alias_rules, tuple)
    assert controller.input_revision == 0


def test_alias_change_increments_revision_and_invalidates_plan(
    tmp_path: Path,
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _ready_plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)

    changed = controller.set_artist_alias_rules(
        (ArtistAliasRule("Raw", "Canonical"),)
    )

    assert changed
    assert controller.input_revision == 2
    assert controller.active_plan is None
    assert controller.plan_revision is None
    assert controller.preview_summary == "尚無預覽"
    assert not controller.derive_ui_state().rename_enabled


def test_identical_aliases_do_not_change_revision_or_plan(tmp_path: Path) -> None:
    rules = (ArtistAliasRule("Raw", "Canonical"),)
    controller = ApplicationController(artist_alias_rules=rules)
    controller.select_folder(tmp_path)
    plan = _ready_plan(tmp_path)
    controller.accept_plan(plan, revision=controller.input_revision)
    revision = controller.input_revision

    changed = controller.set_artist_alias_rules(rules)

    assert not changed
    assert controller.input_revision == revision
    assert controller.active_plan is plan
    assert controller.plan_revision == revision


def test_alias_change_preserves_execution_and_undo_slot(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _ready_plan(tmp_path)
    execution = _successful_execution(plan)
    controller.record_execution_result(execution)
    undo_executor = controller.undo_executor

    controller.set_artist_alias_rules((ArtistAliasRule("A", "B"),))

    assert controller.latest_execution is execution
    assert controller.undoable_execution is execution
    assert controller.undo_executor is undo_executor
    assert controller.derive_ui_state().undo_enabled


def test_invalid_alias_config_is_not_applied() -> None:
    initial = (ArtistAliasRule("Raw", "Canonical"),)
    controller = ApplicationController(artist_alias_rules=initial)

    with pytest.raises(ArtistAliasRuleSetError):
        controller.set_artist_alias_rules(
            (
                ArtistAliasRule("A", "B"),
                ArtistAliasRule("B", "A"),
            )
        )

    assert controller.artist_alias_rules == initial
    assert controller.input_revision == 0


def test_scan_request_captures_alias_snapshot(tmp_path: Path) -> None:
    rules = (ArtistAliasRule("Raw", "Canonical"),)
    controller = ApplicationController(artist_alias_rules=rules)
    controller.select_folder(tmp_path)

    request = controller.begin_scan()

    assert request is not None
    assert request.artist_alias_rules == rules
    assert isinstance(request.artist_alias_rules, tuple)


def test_stale_scan_result_is_rejected_after_alias_change(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None

    controller.set_artist_alias_rules((ArtistAliasRule("Raw", "Canonical"),))
    accepted = controller.finish_scan(
        ScanResult(
            request.task_id,
            request.revision,
            (),
            RenamePlan(()),
        )
    )

    assert not accepted
    assert controller.active_plan is None
    assert controller.busy_task is BusyTask.NONE


def test_nonfatal_startup_warning_does_not_disable_scanning(
    tmp_path: Path,
) -> None:
    details = "malformed_json: bad settings"
    controller = ApplicationController(settings_warning_details=details)

    assert controller.artist_alias_rules == ()
    assert "無法載入" in controller.batch_message
    assert controller.settings_warning_details == details
    controller.select_folder(tmp_path)
    assert controller.derive_ui_state().scan_enabled

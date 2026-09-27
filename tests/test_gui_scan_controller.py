from __future__ import annotations

from pathlib import Path

from music_renamer_core import RenamePlan, RenamePlanItem, RenameStatus
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.workers import ScanFailure, ScanResult


def _plan(folder: Path, *statuses: RenameStatus) -> RenamePlan:
    return RenamePlan(
        tuple(
            RenamePlanItem(
                source_path=folder / f"source-{index}.opus",
                destination_path=folder / f"target-{index}.opus",
                metadata=None,
                status=status,
            )
            for index, status in enumerate(statuses)
        )
    )


def _result(request, plan: RenamePlan) -> ScanResult:
    return ScanResult(
        request.task_id,
        request.revision,
        tuple(item.source_path for item in plan.items),
        plan,
    )


def test_scan_starts_busy_and_rejects_concurrent_scan(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)

    request = controller.begin_scan()

    assert request is not None
    assert request.folder == tmp_path
    assert request.template_text == "{artist} - {title}"
    assert controller.busy_task is BusyTask.SCANNING
    assert controller.begin_scan() is None
    assert not controller.derive_ui_state().scan_enabled


def test_valid_result_sets_plan_revision_summary_and_rename_policy(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None
    plan = _plan(tmp_path, RenameStatus.READY, RenameStatus.WARNING, RenameStatus.UNCHANGED)

    assert controller.finish_scan(_result(request, plan))
    assert controller.active_plan is plan
    assert controller.plan_revision == request.revision
    assert controller.busy_task is BusyTask.NONE
    assert controller.derive_ui_state().rename_enabled
    assert controller.preview_summary == "3 files · 1 ready · 1 warnings · 0 error · 1 unchanged"
    assert controller.batch_message == "Preview ready."


def test_stale_result_is_discarded_without_overwriting_new_message(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None
    controller.set_template_text("{title}")

    assert not controller.finish_scan(_result(request, _plan(tmp_path, RenameStatus.READY)))
    assert controller.busy_task is BusyTask.NONE
    assert controller.active_plan is None
    assert controller.plan_revision is None
    assert controller.batch_message == "No preview"
    assert not controller.derive_ui_state().rename_enabled


def test_folder_change_invalidates_result_and_undo_scope(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path / "first")
    request = controller.begin_scan()
    assert request is not None
    controller.select_folder(tmp_path / "second")

    assert not controller.finish_scan(_result(request, _plan(tmp_path, RenameStatus.READY)))
    assert controller.active_plan is None
    assert controller.preview_summary == "No preview"


def test_old_completion_cannot_clear_newer_busy_task(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    old = controller.begin_scan()
    assert old is not None
    controller.set_busy_task(BusyTask.RENAMING)

    assert not controller.finish_scan(_result(old, _plan(tmp_path, RenameStatus.READY)))
    assert controller.busy_task is BusyTask.RENAMING


def test_old_completion_cannot_clear_newer_scan(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    old = controller.begin_scan()
    assert old is not None
    controller.set_busy_task(BusyTask.NONE)
    current = controller.begin_scan()
    assert current is not None

    assert not controller.finish_scan(_result(old, _plan(tmp_path, RenameStatus.READY)))
    assert controller.busy_task is BusyTask.SCANNING
    assert controller.finish_scan(_result(current, _plan(tmp_path, RenameStatus.WARNING)))
    assert controller.derive_ui_state().rename_enabled


def test_empty_result_and_failure_never_enable_rename(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None
    assert controller.finish_scan(_result(request, _plan(tmp_path)))
    assert controller.active_plan is not None
    assert controller.batch_message == "No supported .opus or .m4a files found."
    assert not controller.derive_ui_state().rename_enabled

    request = controller.begin_scan()
    assert request is not None
    assert controller.finish_scan(
        ScanResult(request.task_id, request.revision, failure=ScanFailure("OSError", "access denied"))
    )
    assert controller.active_plan is None
    assert controller.batch_message == "Scan failed: access denied"
    assert controller.busy_task is BusyTask.NONE
    assert not controller.derive_ui_state().rename_enabled


def test_error_and_all_unchanged_plans_disable_rename(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    for statuses in (
        (RenameStatus.ERROR,),
        (RenameStatus.READY, RenameStatus.ERROR),
        (RenameStatus.UNCHANGED,),
    ):
        request = controller.begin_scan()
        assert request is not None
        controller.finish_scan(_result(request, _plan(tmp_path, *statuses)))
        assert not controller.derive_ui_state().rename_enabled


def test_template_and_folder_change_clear_existing_preview(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None
    controller.finish_scan(_result(request, _plan(tmp_path, RenameStatus.READY)))

    controller.set_template_text("{title}")
    assert controller.active_plan is None
    assert controller.preview_summary == "No preview"

    request = controller.begin_scan()
    assert request is not None
    controller.finish_scan(_result(request, _plan(tmp_path, RenameStatus.READY)))
    controller.select_folder(tmp_path / "other")
    assert controller.active_plan is None
    assert controller.preview_summary == "No preview"


def test_invalid_template_revision_rejects_stale_scan_result(tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None

    controller.set_template_text("{artist")

    assert not controller.template_validation.is_valid
    assert not controller.finish_scan(
        _result(request, _plan(tmp_path, RenameStatus.READY))
    )
    assert controller.active_plan is None
    assert controller.preview_summary == "No preview"
    assert not controller.derive_ui_state().scan_enabled
    assert not controller.derive_ui_state().rename_enabled

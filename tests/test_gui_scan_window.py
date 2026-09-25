from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest
from PySide6.QtCore import Qt

from music_renamer_core import RenamePlan, RenamePlanItem, RenameStatus
from music_renamer_gui.controller import ApplicationController, BusyTask
from music_renamer_gui.main_window import MainWindow
from music_renamer_gui.workers import ScanRequest, ScanResult


class FakeScanRunner:
    def __init__(self) -> None:
        self.requests: list[ScanRequest] = []
        self.callbacks: list[Callable[[ScanResult], None]] = []

    def submit(self, request: ScanRequest, on_result: Callable[[ScanResult], None]) -> None:
        self.requests.append(request)
        self.callbacks.append(on_result)

    def finish(self, plan: RenamePlan, *, index: int = -1) -> None:
        request = self.requests[index]
        self.callbacks[index](
            ScanResult(
                request.task_id,
                request.revision,
                tuple(item.source_path for item in plan.items),
                plan,
            )
        )


def _plan(folder: Path, *statuses: RenameStatus) -> RenamePlan:
    return RenamePlan(
        tuple(
            RenamePlanItem(
                source_path=folder / f"old-{index}.opus",
                destination_path=folder / f"new-{index}.opus",
                metadata=None,
                status=status,
            )
            for index, status in enumerate(statuses)
        )
    )


def test_scan_click_busy_and_completed_plan_updates_table(qtbot, tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    runner = FakeScanRunner()
    window = MainWindow(controller, scan_runner=runner)
    qtbot.addWidget(window)

    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)
    assert len(runner.requests) == 1
    assert controller.busy_task is BusyTask.SCANNING
    assert not window.scan_button.isEnabled()
    assert not window.browse_button.isEnabled()
    assert not window.template_edit.isEnabled()
    assert not window.rename_button.isEnabled()

    runner.finish(_plan(tmp_path, RenameStatus.READY, RenameStatus.WARNING))
    assert controller.busy_task is BusyTask.NONE
    assert window.preview_model.rowCount() == 2
    assert window.preview_model.index(0, 4).data() == "Ready"
    assert window.rename_button.isEnabled()
    assert window.summary_label.text().startswith("2 files · 1 ready · 1 warnings")


def test_template_edit_and_folder_change_clear_table(qtbot, tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    runner = FakeScanRunner()
    window = MainWindow(controller, scan_runner=runner)
    qtbot.addWidget(window)
    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)
    runner.finish(_plan(tmp_path, RenameStatus.READY))
    assert window.preview_model.rowCount() == 1

    window.template_edit.setText("{title}")
    assert window.preview_model.rowCount() == 0
    assert window.summary_label.text() == "No preview"
    assert not window.rename_button.isEnabled()

    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)
    runner.finish(_plan(tmp_path, RenameStatus.WARNING))
    assert window.preview_model.rowCount() == 1
    controller.select_folder(tmp_path / "other")
    window.render_state()
    assert window.preview_model.rowCount() == 0
    assert not window.rename_button.isEnabled()


def test_worker_error_and_stale_result_do_not_display_old_plan(qtbot, tmp_path: Path) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    runner = FakeScanRunner()
    window = MainWindow(controller, scan_runner=runner)
    qtbot.addWidget(window)
    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)
    controller.set_template_text("{title}")
    window.render_state()

    runner.finish(_plan(tmp_path, RenameStatus.READY))
    assert window.preview_model.rowCount() == 0
    assert window.summary_label.text() == "No preview"
    assert window.batch_message_label.text() == "No preview"
    assert not window.rename_button.isEnabled()


def test_runner_submission_failure_restores_idle_and_shows_batch_error(
    qtbot, tmp_path: Path
) -> None:
    class FailingRunner:
        def submit(self, request, on_result) -> None:
            raise RuntimeError("Worker unavailable")

    controller = ApplicationController()
    controller.select_folder(tmp_path)
    window = MainWindow(controller, scan_runner=FailingRunner())
    qtbot.addWidget(window)

    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)

    assert controller.busy_task is BusyTask.NONE
    assert controller.active_plan is None
    assert window.preview_model.rowCount() == 0
    assert window.batch_message_label.text() == "Scan failed: Worker unavailable"
    assert not window.rename_button.isEnabled()


@pytest.mark.parametrize(
    ("statuses", "expected_enabled"),
    [
        ((RenameStatus.WARNING,), True),
        ((RenameStatus.READY, RenameStatus.ERROR), False),
        ((RenameStatus.UNCHANGED,), False),
    ],
)
def test_rename_button_reflects_whole_plan_not_row_selection(
    qtbot, tmp_path: Path, statuses: tuple[RenameStatus, ...], expected_enabled: bool
) -> None:
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    runner = FakeScanRunner()
    window = MainWindow(controller, scan_runner=runner)
    qtbot.addWidget(window)
    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)
    runner.finish(_plan(tmp_path, *statuses))

    assert window.rename_button.isEnabled() is expected_enabled
    window.preview_table.selectRow(0)
    assert window.rename_button.isEnabled() is expected_enabled

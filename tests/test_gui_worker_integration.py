from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from music_renamer_core import RenameStatus
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.table_model import PreviewTableModel
from music_renamer_gui.workers import ScanRequest, ThreadPoolScanRunner, plan_folder


def test_empty_folder_produces_real_empty_core_plan(tmp_path: Path) -> None:
    result = plan_folder(ScanRequest(1, 7, tmp_path, "{artist} - {title}"))

    assert result.failure is None
    assert result.plan is not None
    assert result.plan.items == ()
    assert result.candidate_paths == ()
    assert result.revision == 7


def test_enumeration_error_is_structured_failure(tmp_path: Path, capsys) -> None:
    result = plan_folder(ScanRequest(1, 0, tmp_path / "missing", "{title}"))

    assert result.plan is None
    assert result.failure is not None
    assert result.failure.kind == "FileNotFoundError"
    assert "Traceback" in capsys.readouterr().err


def test_invalid_audio_is_a_core_error_row_not_batch_failure(tmp_path: Path) -> None:
    invalid = tmp_path / "broken.opus"
    invalid.write_bytes(b"not opus audio")

    result = plan_folder(ScanRequest(1, 0, tmp_path, "{artist} - {title}"))

    assert result.failure is None
    assert result.plan is not None
    assert result.candidate_paths == (invalid,)
    assert len(result.plan.items) == 1
    assert result.plan.items[0].status is RenameStatus.ERROR
    assert result.plan.items[0].issues


def test_threadpool_worker_delivers_result_on_gui_thread(qtbot, tmp_path: Path) -> None:
    runner = ThreadPoolScanRunner()
    received = []
    runner.submit(
        ScanRequest(1, 0, tmp_path, "{title}"),
        lambda result: received.append((result, QThread.currentThread())),
    )

    qtbot.waitUntil(lambda: bool(received))
    assert received[0][0].plan is not None
    assert received[0][1] == QApplication.instance().thread()


def _real_sample(suffix: str) -> Path:
    folder = Path(__file__).parents[1] / "test_samples"
    matches = list(folder.glob(f"*format-{'774' if suffix == '.opus' else '141'}*{suffix}"))
    if len(matches) != 1:
        pytest.skip(f"Ignored real {suffix} sample is not available")
    return matches[0]


@pytest.mark.parametrize("suffix", [".opus", ".m4a"])
def test_real_sample_copy_discovery_planner_controller_preview(
    tmp_path: Path, suffix: str
) -> None:
    original = _real_sample(suffix)
    original_hash = hashlib.sha256(original.read_bytes()).hexdigest()
    copied = tmp_path / f"source{suffix}"
    shutil.copy2(original, copied)
    copied_hash = hashlib.sha256(copied.read_bytes()).hexdigest()
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None

    result = plan_folder(request)
    assert result.failure is None
    assert result.candidate_paths == (copied,)
    assert controller.finish_scan(result)
    assert controller.active_plan is result.plan
    assert controller.plan_revision == controller.input_revision
    assert controller.derive_ui_state().rename_enabled
    model = PreviewTableModel()
    model.set_plan(controller.active_plan)

    assert model.rowCount() == 1
    item = model.item_at(0)
    assert item.status is RenameStatus.READY
    assert item.metadata is not None
    assert item.metadata.artist == "Frédéric Chopin"
    assert item.metadata.title == "Nocturne No. 2 in E flat Major, Op. 9,2"
    assert model.index(0, 0).data() == f"source{suffix}"
    assert model.index(0, 1).data() == (
        "Frédéric Chopin - Nocturne No. 2 in E flat Major, Op. 9,2" + suffix
    )
    assert copied.exists()
    assert hashlib.sha256(copied.read_bytes()).hexdigest() == copied_hash == original_hash
    assert hashlib.sha256(original.read_bytes()).hexdigest() == original_hash

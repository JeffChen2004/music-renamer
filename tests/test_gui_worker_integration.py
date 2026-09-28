from __future__ import annotations

import base64
import hashlib
import shutil
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from music_renamer_core import (
    ArtistAliasRule,
    ExecutionResult,
    MutagenMetadataReader,
    RenamePlan,
    RenameStatus,
    TransactionOutcome,
    UndoExecutor,
    UndoOutcome,
    UndoResult,
)
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.table_model import PreviewTableModel
from music_renamer_gui.settings import ArtistAliasSettingsStore
from music_renamer_gui.workers import (
    ExecutionRequest,
    PreflightRequest,
    ScanRequest,
    ThreadPoolOperationRunner,
    ThreadPoolScanRunner,
    UndoRequest,
    execute_undo,
    execute_plan,
    plan_folder,
)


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


def test_operation_threadpool_delivers_preflight_and_execution_on_gui_thread(
    qtbot,
) -> None:
    runner = ThreadPoolOperationRunner(undo_executor=UndoExecutor())
    plan = RenamePlan(())
    preflight_received = []
    runner.submit_preflight(
        PreflightRequest(1, 0, plan),
        lambda result: preflight_received.append((result, QThread.currentThread())),
    )
    qtbot.waitUntil(lambda: bool(preflight_received))
    assert preflight_received[0][0].preflight_result.is_valid
    assert preflight_received[0][1] == QApplication.instance().thread()

    execution_received = []
    runner.submit_execution(
        ExecutionRequest(2, 0, plan, False),
        lambda result: execution_received.append((result, QThread.currentThread())),
    )
    qtbot.waitUntil(lambda: bool(execution_received))
    assert execution_received[0][0].execution_result.outcome is TransactionOutcome.NO_OP
    assert execution_received[0][1] == QApplication.instance().thread()

    now = datetime.now(timezone.utc)
    transaction = ExecutionResult(
        uuid4(), plan.plan_id, now, now, TransactionOutcome.SUCCEEDED, ()
    )
    undo_received = []
    runner.submit_undo(
        UndoRequest(3, 0, transaction),
        lambda result: undo_received.append((result, QThread.currentThread())),
    )
    qtbot.waitUntil(lambda: bool(undo_received))
    assert undo_received[0][0].undo_result.outcome is UndoOutcome.PREFLIGHT_REJECTED
    assert undo_received[0][1] == QApplication.instance().thread()


def test_unexpected_executor_exception_becomes_structured_worker_failure(capsys) -> None:
    class ExplodingExecutor:
        def execute(self, plan, *, allow_warnings=False):
            raise RuntimeError("unexpected executor failure")

    plan = RenamePlan(())
    result = execute_plan(
        ExecutionRequest(1, 0, plan, False),
        executor=ExplodingExecutor(),
    )

    assert result.execution_result is None
    assert result.failure is not None
    assert result.failure.kind == "RuntimeError"
    assert result.failure.message == "unexpected executor failure"
    assert "Traceback" in capsys.readouterr().err


def test_undo_worker_success_and_unexpected_exception_are_structured(capsys) -> None:
    now = datetime.now(timezone.utc)
    transaction = ExecutionResult(
        uuid4(), uuid4(), now, now, TransactionOutcome.SUCCEEDED, ()
    )
    expected = UndoResult(
        uuid4(), transaction.transaction_id, now, now, UndoOutcome.SUCCEEDED, ()
    )

    class SuccessfulUndoExecutor:
        def undo(self, received):
            assert received is transaction
            return expected

    success = execute_undo(
        UndoRequest(1, 4, transaction), executor=SuccessfulUndoExecutor()
    )
    assert success.undo_result is expected
    assert success.failure is None

    class ExplodingUndoExecutor:
        def undo(self, received):
            raise RuntimeError("unexpected undo failure")

    failure = execute_undo(
        UndoRequest(2, 4, transaction), executor=ExplodingUndoExecutor()
    )
    assert failure.undo_result is None
    assert failure.failure is not None
    assert failure.failure.kind == "RuntimeError"
    assert failure.failure.message == "unexpected undo failure"
    assert "Traceback" in capsys.readouterr().err


def _real_sample(suffix: str) -> Path:
    folder = Path(__file__).parents[1] / "test_samples"
    matches = list(folder.glob(f"*format-{'774' if suffix == '.opus' else '141'}*{suffix}"))
    if len(matches) != 1:
        pytest.skip(f"Ignored real {suffix} sample is not available")
    return matches[0]


def _embedded_cover(path: Path) -> bytes:
    if path.suffix.lower() == ".opus":
        return base64.b64decode(OggOpus(path).tags["METADATA_BLOCK_PICTURE"][0])
    return bytes(MP4(path).tags["covr"][0])


@pytest.mark.parametrize("suffix", [".opus", ".m4a"])
def test_real_sample_copy_discovery_planner_controller_preview(
    tmp_path: Path, suffix: str
) -> None:
    original = _real_sample(suffix)
    original_hash = hashlib.sha256(original.read_bytes()).hexdigest()
    original_metadata = MutagenMetadataReader().read(original)
    original_cover = _embedded_cover(original)
    copied = tmp_path / f"source{suffix}"
    shutil.copy2(original, copied)
    copied_hash = hashlib.sha256(copied.read_bytes()).hexdigest()
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.set_template_text("【{artist}】 {title}")
    assert controller.template_validation.is_valid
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
        "【Frédéric Chopin】 Nocturne No. 2 in E flat Major, Op. 9,2" + suffix
    )
    assert item.destination_path is not None
    assert model.index(0, 1).data() == item.destination_path.name
    assert model.index(0, 4).data() == "就緒"
    assert model.index(0, 5).data() == ""
    assert copied.exists()
    assert hashlib.sha256(copied.read_bytes()).hexdigest() == copied_hash == original_hash
    assert hashlib.sha256(original.read_bytes()).hexdigest() == original_hash
    assert MutagenMetadataReader().read(copied) == original_metadata
    assert MutagenMetadataReader().read(original) == original_metadata
    assert _embedded_cover(copied) == original_cover
    assert _embedded_cover(original) == original_cover


@pytest.mark.parametrize("suffix", [".opus", ".m4a"])
def test_alias_snapshot_drives_worker_core_plan_and_preview(
    tmp_path: Path, suffix: str, monkeypatch
) -> None:
    original = _real_sample(suffix)
    copied = tmp_path / f"source{suffix}"
    shutil.copy2(original, copied)
    rules = (ArtistAliasRule("Frédéric Chopin", "Fryderyk Chopin"),)
    settings_load_called = False

    def fail_if_worker_loads_settings(self):
        nonlocal settings_load_called
        settings_load_called = True
        raise AssertionError("worker must not read settings")

    monkeypatch.setattr(ArtistAliasSettingsStore, "load", fail_if_worker_loads_settings)
    controller = ApplicationController(artist_alias_rules=rules)
    controller.select_folder(tmp_path)
    controller.set_template_text("【{artist}】 {title}")
    request = controller.begin_scan()
    assert request is not None
    assert request.artist_alias_rules == rules

    result = plan_folder(request)
    assert result.failure is None
    assert controller.finish_scan(result)
    model = PreviewTableModel()
    model.set_plan(controller.active_plan)
    item = model.item_at(0)

    assert not settings_load_called
    assert item.status is RenameStatus.READY
    assert item.metadata is not None
    assert item.metadata.artist == "Frédéric Chopin"
    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == "Fryderyk Chopin"
    assert item.destination_path is not None
    assert model.index(0, 1).data() == item.destination_path.name
    assert model.index(0, 1).data() == (
        "【Fryderyk Chopin】 Nocturne No. 2 in E flat Major, Op. 9,2" + suffix
    )
    assert model.index(0, 2).data() == "Fryderyk Chopin"
    assert model.index(0, 4).data() == "就緒"
    assert controller.derive_ui_state().rename_enabled


def test_invalid_direct_worker_alias_snapshot_is_a_structured_failure(
    tmp_path: Path,
) -> None:
    request = ScanRequest(
        1,
        0,
        tmp_path,
        "{artist} - {title}",
        (
            ArtistAliasRule("A", "B"),
            ArtistAliasRule("B", "A"),
        ),
    )

    result = plan_folder(request)

    assert result.plan is None
    assert result.failure is not None
    assert result.failure.kind == "ArtistAliasRuleSetError"

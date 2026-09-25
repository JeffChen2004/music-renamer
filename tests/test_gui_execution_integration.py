from __future__ import annotations

import base64
import hashlib
import shutil
from pathlib import Path

import pytest
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus

from music_renamer_core import (
    MutagenMetadataReader,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TransactionOutcome,
    capture_file_identity,
)
from music_renamer_gui.controller import ApplicationController, PreflightDisposition
from music_renamer_gui.table_model import PreviewTableModel
from music_renamer_gui.workers import check_plan, execute_plan, plan_folder


SAMPLE_DIRECTORY = Path(__file__).parents[1] / "test_samples"
TITLE = "Nocturne No. 2 in E flat Major, Op. 9,2"


def _sample(suffix: str) -> Path:
    format_id = "774" if suffix == ".opus" else "141"
    matches = list(SAMPLE_DIRECTORY.glob(f"*format-{format_id}*{suffix}"))
    if len(matches) != 1:
        pytest.skip(f"Ignored real {suffix} sample is not available")
    return matches[0]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cover(path: Path) -> bytes:
    if path.suffix.lower() == ".opus":
        return base64.b64decode(OggOpus(path).tags["METADATA_BLOCK_PICTURE"][0])
    return bytes(MP4(path).tags["covr"][0])


def _preview(controller: ApplicationController):
    request = controller.begin_scan(preserve_message=True)
    assert request is not None
    result = plan_folder(request)
    assert result.failure is None
    assert controller.finish_scan(result)
    return result.plan


def _check_and_begin_execution(
    controller: ApplicationController, *, allow_warnings: bool
):
    preflight_request = controller.begin_preflight()
    assert preflight_request is not None
    preflight_result = check_plan(preflight_request)
    assert preflight_result.failure is None
    assert (
        controller.finish_preflight(preflight_result)
        is PreflightDisposition.READY
    )
    execution_request = controller.begin_execution(
        preflight_request.task_id,
        allow_warnings=allow_warnings,
    )
    assert execution_request is not None
    return execution_request


@pytest.mark.parametrize("suffix", [".opus", ".m4a"])
def test_real_sample_gui_preview_execute_and_rescan_preserves_content(
    tmp_path: Path, suffix: str
) -> None:
    original = _sample(suffix)
    source = tmp_path / f"source{suffix}"
    shutil.copy2(original, source)
    original_hash = _sha256(original)
    original_metadata = MutagenMetadataReader().read(original)
    original_cover = _cover(original)
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _preview(controller)
    assert plan is not None
    assert plan.items[0].status is RenameStatus.READY
    destination = plan.items[0].destination_path
    assert destination == tmp_path / f"Frédéric Chopin - {TITLE}{suffix}"

    execution_request = _check_and_begin_execution(
        controller, allow_warnings=False
    )
    worker_result = execute_plan(execution_request)
    assert worker_result.failure is None
    assert worker_result.execution_result is not None
    assert worker_result.execution_result.outcome is TransactionOutcome.SUCCEEDED
    assert controller.finish_execution(worker_result)

    assert not source.exists()
    assert destination.exists()
    assert _sha256(destination) == original_hash
    assert MutagenMetadataReader().read(destination) == original_metadata
    assert _cover(destination) == original_cover
    assert _sha256(original) == original_hash
    assert MutagenMetadataReader().read(original) == original_metadata
    assert _cover(original) == original_cover

    fresh_plan = _preview(controller)
    assert fresh_plan is not None
    assert fresh_plan.items[0].status is RenameStatus.UNCHANGED
    model = PreviewTableModel()
    model.set_plan(fresh_plan)
    assert model.rowCount() == 1
    assert model.index(0, 0).data() == destination.name
    assert not controller.derive_ui_state().rename_enabled


def _manual_plan(
    source: Path,
    destination: Path,
    *,
    status: RenameStatus = RenameStatus.READY,
) -> RenamePlan:
    return RenamePlan(
        (
            RenamePlanItem(
                source_path=source,
                destination_path=destination,
                metadata=None,
                status=status,
                source_identity=capture_file_identity(source),
                warnings=("User acknowledgement required",)
                if status is RenameStatus.WARNING
                else (),
            ),
        )
    )


def test_warning_cancel_is_zero_mutation_then_explicit_approval_executes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "old.opus"
    destination = tmp_path / "new.opus"
    source.write_bytes(b"audio payload")
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _manual_plan(source, destination, status=RenameStatus.WARNING)
    controller.accept_plan(plan, revision=controller.input_revision)
    preflight_request = controller.begin_preflight()
    assert preflight_request is not None
    assert controller.finish_preflight(check_plan(preflight_request)) is PreflightDisposition.READY

    assert controller.cancel_preflight_confirmation(preflight_request.task_id)
    assert source.read_bytes() == b"audio payload"
    assert not destination.exists()

    execution_request = _check_and_begin_execution(controller, allow_warnings=True)
    worker_result = execute_plan(execution_request)
    assert worker_result.execution_result is not None
    assert worker_result.execution_result.outcome is TransactionOutcome.SUCCEEDED
    assert controller.finish_execution(worker_result)
    assert not source.exists()
    assert destination.read_bytes() == b"audio payload"


def test_destination_race_is_rejected_without_overwrite_and_refreshes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "old.opus"
    destination = tmp_path / "new.opus"
    source.write_bytes(b"source payload")
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.accept_plan(
        _manual_plan(source, destination), revision=controller.input_revision
    )
    execution_request = _check_and_begin_execution(controller, allow_warnings=False)
    destination.write_bytes(b"unrelated destination")

    worker_result = execute_plan(execution_request)

    assert worker_result.execution_result is not None
    assert worker_result.execution_result.outcome is TransactionOutcome.PREFLIGHT_REJECTED
    assert controller.finish_execution(worker_result)
    assert source.read_bytes() == b"source payload"
    assert destination.read_bytes() == b"unrelated destination"
    fresh_plan = _preview(controller)
    assert fresh_plan is not None
    assert not controller.derive_ui_state().rename_enabled


def test_source_modification_race_is_rejected_without_unsafe_rename(
    tmp_path: Path,
) -> None:
    source = tmp_path / "old.m4a"
    destination = tmp_path / "new.m4a"
    source.write_bytes(b"original")
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.accept_plan(
        _manual_plan(source, destination), revision=controller.input_revision
    )
    execution_request = _check_and_begin_execution(controller, allow_warnings=False)
    source.write_bytes(b"modified and different length")

    worker_result = execute_plan(execution_request)

    assert worker_result.execution_result is not None
    assert worker_result.execution_result.outcome is TransactionOutcome.PREFLIGHT_REJECTED
    assert controller.finish_execution(worker_result)
    assert source.read_bytes() == b"modified and different length"
    assert not destination.exists()
    fresh_plan = _preview(controller)
    assert fresh_plan is not None
    assert not controller.derive_ui_state().rename_enabled

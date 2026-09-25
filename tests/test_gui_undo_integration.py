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
    UndoOutcome,
    capture_file_identity,
)
from music_renamer_gui.controller import ApplicationController, PreflightDisposition
from music_renamer_gui.workers import check_plan, execute_plan, execute_undo, plan_folder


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


def _refresh(controller: ApplicationController) -> RenamePlan:
    request = controller.begin_scan(preserve_message=True)
    assert request is not None
    result = plan_folder(request)
    assert result.failure is None
    assert result.plan is not None
    assert controller.finish_scan(result)
    return result.plan


def _execute_current_plan(controller: ApplicationController):
    preflight_request = controller.begin_preflight()
    assert preflight_request is not None
    checked = check_plan(preflight_request)
    assert checked.failure is None
    assert controller.finish_preflight(checked) is PreflightDisposition.READY
    execution_request = controller.begin_execution(
        preflight_request.task_id, allow_warnings=False
    )
    assert execution_request is not None
    result = execute_plan(execution_request)
    assert result.failure is None
    assert result.execution_result is not None
    assert result.execution_result.outcome is TransactionOutcome.SUCCEEDED
    assert controller.finish_execution(result)
    return result.execution_result


def _undo_latest(controller: ApplicationController):
    request = controller.begin_undo()
    assert request is not None
    result = execute_undo(request, executor=controller.undo_executor)
    assert result.failure is None
    assert result.undo_result is not None
    assert controller.finish_undo(result)
    return result.undo_result


def _manual_plan(folder: Path, mapping: dict[str, str]) -> RenamePlan:
    return RenamePlan(
        tuple(
            RenamePlanItem(
                source_path=folder / source,
                destination_path=folder / destination,
                metadata=None,
                status=RenameStatus.READY,
                source_identity=capture_file_identity(folder / source),
            )
            for source, destination in mapping.items()
        )
    )


@pytest.mark.parametrize(
    ("contents", "mapping"),
    [
        ({"a.opus": b"A"}, {"a.opus": "renamed-a.opus"}),
        (
            {"a.opus": b"A", "b.opus": b"B"},
            {"a.opus": "renamed-a.opus", "b.opus": "renamed-b.opus"},
        ),
        (
            {"a.opus": b"A", "b.opus": b"B"},
            {"a.opus": "b.opus", "b.opus": "c.opus"},
        ),
        (
            {"a.opus": b"A", "b.opus": b"B"},
            {"a.opus": "b.opus", "b.opus": "a.opus"},
        ),
        (
            {"a.opus": b"A", "b.opus": b"B", "c.opus": b"C"},
            {"a.opus": "b.opus", "b.opus": "c.opus", "c.opus": "a.opus"},
        ),
    ],
    ids=("single", "independent", "chain", "swap", "cycle"),
)
def test_application_rename_rescan_undo_rescan_restores_original_layout(
    tmp_path: Path,
    contents: dict[str, bytes],
    mapping: dict[str, str],
) -> None:
    for name, payload in contents.items():
        (tmp_path / name).write_bytes(payload)
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _manual_plan(tmp_path, mapping)
    controller.accept_plan(plan, revision=controller.input_revision)

    _execute_current_plan(controller)
    _refresh(controller)
    undo = _undo_latest(controller)

    assert undo.outcome is UndoOutcome.SUCCEEDED
    assert controller.undoable_execution is None
    fresh = _refresh(controller)
    assert fresh is controller.active_plan
    for name, payload in contents.items():
        assert (tmp_path / name).read_bytes() == payload
    for destination in set(mapping.values()) - set(contents):
        assert not (tmp_path / destination).exists()
    assert not list(tmp_path.glob(".music-renamer-*.tmp"))


@pytest.mark.parametrize("interference", ["modified", "missing", "source_occupied"])
def test_external_change_rejects_undo_and_preserves_retry_slot(
    tmp_path: Path, interference: str
) -> None:
    source = tmp_path / "old.opus"
    destination = tmp_path / "new.opus"
    source.write_bytes(b"original payload")
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    controller.accept_plan(
        _manual_plan(tmp_path, {source.name: destination.name}),
        revision=controller.input_revision,
    )
    execution = _execute_current_plan(controller)
    _refresh(controller)

    if interference == "modified":
        destination.write_bytes(b"externally modified and different length")
    elif interference == "missing":
        destination.unlink()
    else:
        source.write_bytes(b"unrelated occupant")

    undo_request = controller.begin_undo()
    assert undo_request is not None
    worker_result = execute_undo(
        undo_request, executor=controller.undo_executor
    )

    assert worker_result.undo_result is not None
    assert worker_result.undo_result.outcome is UndoOutcome.PREFLIGHT_REJECTED
    assert controller.finish_undo(worker_result)
    assert controller.undoable_execution is execution
    assert "renamed files have changed" in controller.batch_message
    _refresh(controller)
    assert controller.derive_ui_state().undo_enabled
    if interference == "modified":
        assert destination.read_bytes() == b"externally modified and different length"
        assert not source.exists()
    elif interference == "missing":
        assert not destination.exists()
        assert not source.exists()
    else:
        assert source.read_bytes() == b"unrelated occupant"
        assert destination.read_bytes() == b"original payload"
    assert not list(tmp_path.glob(".music-renamer-*.tmp"))


@pytest.mark.parametrize("suffix", [".opus", ".m4a"])
def test_real_sample_gui_rename_and_undo_restores_everything(
    tmp_path: Path, suffix: str
) -> None:
    original = _sample(suffix)
    source = tmp_path / f"source{suffix}"
    shutil.copy2(original, source)
    expected_hash = _sha256(original)
    expected_metadata = MutagenMetadataReader().read(original)
    expected_cover = _cover(original)
    controller = ApplicationController()
    controller.select_folder(tmp_path)
    plan = _refresh(controller)
    destination = plan.items[0].destination_path
    assert destination == tmp_path / f"Frédéric Chopin - {TITLE}{suffix}"

    _execute_current_plan(controller)
    renamed_preview = _refresh(controller)
    assert renamed_preview.items[0].status is RenameStatus.UNCHANGED
    assert destination.exists()
    assert not source.exists()

    undo = _undo_latest(controller)

    assert undo.outcome is UndoOutcome.SUCCEEDED
    restored_preview = _refresh(controller)
    assert restored_preview.items[0].source_path == source
    assert source.exists()
    assert not destination.exists()
    assert _sha256(source) == expected_hash
    assert MutagenMetadataReader().read(source) == expected_metadata
    assert _cover(source) == expected_cover
    assert _sha256(original) == expected_hash
    assert MutagenMetadataReader().read(original) == expected_metadata
    assert _cover(original) == expected_cover
    assert not list(tmp_path.glob(".music-renamer-*.tmp"))

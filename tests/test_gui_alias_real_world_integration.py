from __future__ import annotations

import base64
import hashlib
import shutil
from pathlib import Path
from unicodedata import normalize

import pytest
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from PySide6.QtCore import Qt

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    MutagenMetadataReader,
    RenamePlanner,
    RenameStatus,
    TrackMetadata,
    TransactionOutcome,
    UndoOutcome,
)
from music_renamer_gui.controller import ApplicationController, PreflightDisposition
from music_renamer_gui.settings import ArtistAliasSettingsStore, load_startup_aliases
from music_renamer_gui.table_model import PreviewTableModel
from music_renamer_gui.workers import check_plan, execute_plan, execute_undo, plan_folder


CANONICAL_ARTIST = "TOGENASHI TOGEARI"
OFFICIAL_ARTIST = "GIRLS BAND CRY Channel"
UNICODE_ARTIST = "トゲナシトゲアリ"
TOPIC_ARTIST = "TOGENASHI TOGEARI - Topic"
OFFICIAL_TITLE = (
    "【Official Music Video】トゲナシトゲアリ「偽りの理」 - "
    "アニメ「ガールズバンドクライ」"
)
PRIMARY_TEMPLATE = "【{artist}】 {title}"
EXPLICIT_RULES = (
    ArtistAliasRule(OFFICIAL_ARTIST, CANONICAL_ARTIST),
    ArtistAliasRule(UNICODE_ARTIST, CANONICAL_ARTIST),
    ArtistAliasRule(TOPIC_ARTIST, CANONICAL_ARTIST),
)
SAMPLE_DIRECTORY = Path(__file__).parents[1] / "test_samples"


class MappingReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def _plan(
    source: Path,
    metadata: TrackMetadata,
    rules: tuple[ArtistAliasRule, ...],
):
    return RenamePlanner(
        PRIMARY_TEMPLATE,
        reader=MappingReader({source.name: metadata}),
        normalizer=ArtistAliasNormalizer(rules),
    ).plan([source])


def _scan(controller: ApplicationController):
    request = controller.begin_scan()
    assert request is not None
    result = plan_folder(request)
    assert result.failure is None
    assert result.plan is not None
    assert controller.finish_scan(result)
    return result.plan


def _execute(controller: ApplicationController):
    request = controller.begin_preflight()
    assert request is not None
    checked = check_plan(request)
    assert checked.failure is None
    assert controller.finish_preflight(checked) is PreflightDisposition.READY
    execution_request = controller.begin_execution(
        request.task_id,
        allow_warnings=False,
    )
    assert execution_request is not None
    result = execute_plan(execution_request)
    assert result.failure is None
    assert result.execution_result is not None
    assert result.execution_result.outcome is TransactionOutcome.SUCCEEDED
    assert controller.finish_execution(result)
    return result.execution_result


def _undo(controller: ApplicationController):
    request = controller.begin_undo()
    assert request is not None
    result = execute_undo(request, executor=controller.undo_executor)
    assert result.failure is None
    assert result.undo_result is not None
    assert result.undo_result.outcome is UndoOutcome.SUCCEEDED
    assert controller.finish_undo(result)
    return result.undo_result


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


def test_primary_alias_matrix_and_no_rule_behavior(tmp_path: Path) -> None:
    cases = (
        (CANONICAL_ARTIST, "arrow", (), False),
        (OFFICIAL_ARTIST, OFFICIAL_TITLE, EXPLICIT_RULES, True),
        (UNICODE_ARTIST, "Unicode song", EXPLICIT_RULES, True),
        (TOPIC_ARTIST, "Topic song", EXPLICIT_RULES, True),
    )
    for index, (raw_artist, title, rules, transformed) in enumerate(cases):
        source = tmp_path / f"explicit-{index}.opus"
        source.write_bytes(f"payload-{index}".encode())
        metadata = TrackMetadata(artist=raw_artist, title=title)
        item = _plan(source, metadata, rules).items[0]

        assert item.status is RenameStatus.READY
        assert item.metadata is metadata
        assert item.metadata.artist == raw_artist
        assert item.effective_metadata is not None
        assert item.effective_metadata.artist == CANONICAL_ARTIST
        assert item.effective_metadata.title == title
        assert item.destination_path == tmp_path / (
            f"【{CANONICAL_ARTIST}】 {title}.opus"
        )
        assert item.warnings == ()
        assert len(item.transformations) == int(transformed)
        if transformed:
            transformation = item.transformations[0]
            assert transformation.kind == "artist_alias"
            assert transformation.before == raw_artist
            assert transformation.after == CANONICAL_ARTIST

    for index, raw_artist in enumerate(
        (OFFICIAL_ARTIST, UNICODE_ARTIST, TOPIC_ARTIST)
    ):
        source = tmp_path / f"no-rule-{index}.opus"
        source.write_bytes(f"raw-{index}".encode())
        metadata = TrackMetadata(artist=raw_artist, title="Raw song")
        item = _plan(source, metadata, ()).items[0]

        assert item.effective_metadata is metadata
        assert item.effective_metadata.artist == raw_artist
        assert item.transformations == ()
        assert item.destination_path == tmp_path / f"【{raw_artist}】 Raw song.opus"

    decomposed_artist = normalize("NFD", UNICODE_ARTIST)
    assert normalize("NFC", decomposed_artist) == UNICODE_ARTIST
    source = tmp_path / "nfd-unicode.opus"
    source.write_bytes(b"nfd")
    metadata = TrackMetadata(artist=decomposed_artist, title="NFC song")
    item = _plan(source, metadata, EXPLICIT_RULES).items[0]
    assert item.metadata is metadata
    assert item.metadata.artist == decomposed_artist
    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == CANONICAL_ARTIST
    assert item.transformations[0].rule_key == UNICODE_ARTIST


def test_persistence_restart_scan_and_preview_trace(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "official.opus"
    source.write_bytes(b"deterministic fixture")
    raw = TrackMetadata(artist=OFFICIAL_ARTIST, title=OFFICIAL_TITLE)
    monkeypatch.setattr(
        "music_renamer_core.planner.MutagenMetadataReader",
        lambda: MappingReader({source.name: raw}),
    )
    settings_path = tmp_path / "settings" / "settings.json"
    first_store = ArtistAliasSettingsStore(settings_path)
    assert first_store.save(EXPLICIT_RULES) == EXPLICIT_RULES

    del first_store
    startup = load_startup_aliases(ArtistAliasSettingsStore(settings_path))
    assert startup.warning is None
    assert startup.rules == EXPLICIT_RULES
    controller = ApplicationController(artist_alias_rules=startup.rules)
    controller.select_folder(tmp_path)
    controller.set_template_text(PRIMARY_TEMPLATE)

    plan = _scan(controller)
    item = plan.items[0]
    model = PreviewTableModel()
    model.set_plan(plan)

    assert item.metadata is raw
    assert item.metadata.artist == OFFICIAL_ARTIST
    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == CANONICAL_ARTIST
    assert item.destination_path == tmp_path / f"【{CANONICAL_ARTIST}】 {OFFICIAL_TITLE}.opus"
    assert model.index(0, 1).data() == item.destination_path.name
    assert model.index(0, 2).data() == CANONICAL_ARTIST
    tooltip = model.index(0, 2).data(Qt.ItemDataRole.ToolTipRole)
    assert f"原始藝人：{OFFICIAL_ARTIST}" in tooltip
    assert f"套用後藝人：{CANONICAL_ARTIST}" in tooltip
    assert "規則：藝人別名" in tooltip
    assert controller.derive_ui_state().rename_enabled


def test_alias_edit_and_removal_invalidate_then_replan(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"fixture")
    raw = TrackMetadata(artist=OFFICIAL_ARTIST, title="arrow")
    monkeypatch.setattr(
        "music_renamer_core.planner.MutagenMetadataReader",
        lambda: MappingReader({source.name: raw}),
    )
    store = ArtistAliasSettingsStore(tmp_path / "settings" / "settings.json")
    initial_rules = (ArtistAliasRule(OFFICIAL_ARTIST, CANONICAL_ARTIST),)
    controller = ApplicationController(artist_alias_rules=store.save(initial_rules))
    controller.select_folder(tmp_path)
    controller.set_template_text(PRIMARY_TEMPLATE)
    initial = _scan(controller)
    assert initial.items[0].destination_path == tmp_path / (
        f"【{CANONICAL_ARTIST}】 arrow.opus"
    )

    edited_artist = "TOGENASHI TOGEARI EDITED"
    revision = controller.input_revision
    edited_rules = (ArtistAliasRule(OFFICIAL_ARTIST, edited_artist),)
    assert controller.set_artist_alias_rules(store.save(edited_rules))
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert not controller.derive_ui_state().rename_enabled
    edited = _scan(controller)
    assert edited.items[0].destination_path == tmp_path / (
        f"【{edited_artist}】 arrow.opus"
    )

    revision = controller.input_revision
    assert controller.set_artist_alias_rules(store.save(()))
    assert controller.input_revision == revision + 1
    assert controller.active_plan is None
    assert not controller.derive_ui_state().rename_enabled
    removed = _scan(controller)
    assert removed.items[0].effective_metadata is raw
    assert removed.items[0].transformations == ()
    assert removed.items[0].destination_path == tmp_path / (
        f"【{OFFICIAL_ARTIST}】 arrow.opus"
    )
    assert store.load() == ()


def test_persisted_alias_real_opus_rename_and_undo_preserves_embedded_content(
    tmp_path: Path,
) -> None:
    original = _sample(".opus")
    source = tmp_path / "downloaded.opus"
    shutil.copy2(original, source)
    tagged = OggOpus(source)
    tagged.tags["ARTIST"] = [OFFICIAL_ARTIST]
    tagged.tags["TITLE"] = [OFFICIAL_TITLE]
    tagged.save()
    expected_hash = _sha256(source)
    expected_metadata = MutagenMetadataReader().read(source)
    expected_cover = _cover(source)
    assert expected_metadata.artist == OFFICIAL_ARTIST

    store = ArtistAliasSettingsStore(tmp_path / "settings" / "settings.json")
    store.save(EXPLICIT_RULES)
    startup = load_startup_aliases(ArtistAliasSettingsStore(store.path))
    controller = ApplicationController(artist_alias_rules=startup.rules)
    controller.select_folder(tmp_path)
    controller.set_template_text(PRIMARY_TEMPLATE)
    plan = _scan(controller)
    item = plan.items[0]
    destination = tmp_path / f"【{CANONICAL_ARTIST}】 {OFFICIAL_TITLE}.opus"

    assert item.destination_path == destination
    assert item.metadata is not None
    assert item.metadata.artist == OFFICIAL_ARTIST
    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == CANONICAL_ARTIST
    assert len(item.transformations) == 1
    assert item.status is RenameStatus.READY

    execution = _execute(controller)
    assert execution.operations[0].destination_path == destination
    assert destination.exists()
    assert not source.exists()
    assert _sha256(destination) == expected_hash
    assert MutagenMetadataReader().read(destination) == expected_metadata
    assert MutagenMetadataReader().read(destination).artist == OFFICIAL_ARTIST
    assert _cover(destination) == expected_cover

    controller.set_template_text("{title}")
    assert controller.derive_ui_state().undo_enabled
    _undo(controller)

    assert source.exists()
    assert not destination.exists()
    assert _sha256(source) == expected_hash
    assert MutagenMetadataReader().read(source) == expected_metadata
    assert _cover(source) == expected_cover
    assert controller.artist_alias_rules == EXPLICIT_RULES
    assert ArtistAliasSettingsStore(store.path).load() == EXPLICIT_RULES

    controller.set_template_text(PRIMARY_TEMPLATE)
    future = _scan(controller)
    assert future.items[0].destination_path == destination
    assert future.items[0].effective_metadata is not None
    assert future.items[0].effective_metadata.artist == CANONICAL_ARTIST
    assert not list(tmp_path.rglob(".music-renamer-*.tmp"))


@pytest.mark.parametrize("suffix", [".opus", ".m4a"])
def test_nonmatching_togenashi_aliases_leave_real_downloader_samples_unchanged(
    suffix: str,
) -> None:
    sample = _sample(suffix)
    expected_hash = _sha256(sample)
    expected_metadata = MutagenMetadataReader().read(sample)
    expected_cover = _cover(sample)

    item = RenamePlanner(
        PRIMARY_TEMPLATE,
        normalizer=ArtistAliasNormalizer(EXPLICIT_RULES),
    ).plan([sample]).items[0]

    assert item.metadata == expected_metadata
    assert item.effective_metadata == expected_metadata
    assert item.transformations == ()
    assert item.destination_path == sample.with_name(
        f"【{expected_metadata.artist}】 {expected_metadata.title}{suffix}"
    )
    assert _sha256(sample) == expected_hash
    assert MutagenMetadataReader().read(sample) == expected_metadata
    assert _cover(sample) == expected_cover

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from music_renamer_core import (
    ArtistAliasRule,
    RenameStatus,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TrackMetadata,
)
from music_renamer_gui.controller import ApplicationController
from music_renamer_gui.settings import ApplicationSettingsStore
from music_renamer_gui.workers import (
    NormalizationConfigSnapshot,
    ScanRequest,
    plan_folder,
)


OFFICIAL_PREFIX = "【Official Music Video】"
ANIME_SUFFIX = " - アニメ「ガールズバンドクライ」"


class MappingReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def prefix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text)


def suffix(text: str) -> TitleCleanupRule:
    return TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, text)


def install_reader(monkeypatch, metadata_by_name: dict[str, TrackMetadata]) -> None:
    reader = MappingReader(metadata_by_name)
    monkeypatch.setattr(
        "music_renamer_core.planner.MutagenMetadataReader",
        lambda: reader,
    )


def test_scan_request_keeps_legacy_rule_arguments_in_a_frozen_snapshot(
    tmp_path: Path,
) -> None:
    aliases = (ArtistAliasRule("Raw", "Canonical"),)
    title_rules = (prefix("Official "),)

    request = ScanRequest(
        1,
        2,
        tmp_path,
        "{title}",
        artist_alias_rules=aliases,
        title_cleanup_rules=title_rules,
    )

    assert request.normalization == NormalizationConfigSnapshot(
        aliases,
        title_rules,
    )
    with pytest.raises(FrozenInstanceError):
        request.normalization.title_cleanup_rules = ()  # type: ignore[misc]


def test_worker_composes_fixed_alias_then_title_pipeline_from_snapshot(
    monkeypatch, tmp_path: Path
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw_title = (
        f"{OFFICIAL_PREFIX}トゲナシトゲアリ「偽りの理」{ANIME_SUFFIX}"
    )
    raw = TrackMetadata(
        artist="GIRLS BAND CRY Channel",
        title=raw_title,
        album="Album",
    )
    install_reader(monkeypatch, {source.name: raw})
    settings_load_called = False

    def fail_if_worker_loads_settings(self):
        nonlocal settings_load_called
        settings_load_called = True
        raise AssertionError("worker must not read settings")

    monkeypatch.setattr(ApplicationSettingsStore, "load", fail_if_worker_loads_settings)
    request = ScanRequest(
        1,
        7,
        tmp_path,
        "【{artist}】 {title}",
        normalization=NormalizationConfigSnapshot(
            artist_alias_rules=(
                ArtistAliasRule(
                    "GIRLS BAND CRY Channel",
                    "TOGENASHI TOGEARI",
                ),
            ),
            title_cleanup_rules=(
                prefix(OFFICIAL_PREFIX),
                suffix(ANIME_SUFFIX),
            ),
        ),
    )

    result = plan_folder(request)

    assert not settings_load_called
    assert result.failure is None
    assert result.plan is not None
    assert result.plan.is_safe
    item = result.plan.items[0]
    assert item.status is RenameStatus.READY
    assert item.destination_path == (
        tmp_path / "【TOGENASHI TOGEARI】 トゲナシトゲアリ「偽りの理」.opus"
    )
    assert item.metadata is raw
    assert item.metadata.artist == "GIRLS BAND CRY Channel"
    assert item.metadata.title == raw_title
    assert item.effective_metadata is not None
    assert item.effective_metadata.artist == "TOGENASHI TOGEARI"
    assert item.effective_metadata.title == "トゲナシトゲアリ「偽りの理」"
    assert [transformation.kind for transformation in item.transformations] == [
        "artist_alias",
        "title_remove_prefix",
        "title_remove_suffix",
    ]


def test_old_scan_request_uses_captured_rules_after_controller_changes(
    monkeypatch, tmp_path: Path
) -> None:
    source = tmp_path / "source.opus"
    source.write_bytes(b"source")
    raw = TrackMetadata(
        artist="Artist",
        title=f"{OFFICIAL_PREFIX}Song",
    )
    install_reader(monkeypatch, {source.name: raw})
    controller = ApplicationController(
        title_cleanup_rules=(prefix(OFFICIAL_PREFIX),)
    )
    controller.select_folder(tmp_path)
    request = controller.begin_scan()
    assert request is not None

    controller.set_title_cleanup_rules((suffix(" unused"),))
    result = plan_folder(request)

    assert request.title_cleanup_rules == (prefix(OFFICIAL_PREFIX),)
    assert result.failure is None
    assert result.plan is not None
    assert result.plan.items[0].destination_path == tmp_path / "Artist - Song.opus"


def test_worker_leaves_cleanup_collision_to_core_planner(
    monkeypatch, tmp_path: Path
) -> None:
    first = tmp_path / "first.opus"
    second = tmp_path / "second.opus"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    install_reader(
        monkeypatch,
        {
            first.name: TrackMetadata(
                artist="Artist",
                title="Song [Official MV]",
            ),
            second.name: TrackMetadata(
                artist="Artist",
                title="Song [Lyrics]",
            ),
        },
    )
    request = ScanRequest(
        1,
        0,
        tmp_path,
        "{artist} - {title}",
        normalization=NormalizationConfigSnapshot(
            title_cleanup_rules=(
                suffix(" [Official MV]"),
                suffix(" [Lyrics]"),
            )
        ),
    )

    result = plan_folder(request)

    assert result.failure is None
    assert result.plan is not None
    assert not result.plan.is_safe
    assert [item.status for item in result.plan.items] == [
        RenameStatus.ERROR,
        RenameStatus.ERROR,
    ]
    assert all(
        "duplicate_destination" in {issue.code for issue in item.issues}
        for item in result.plan.items
    )

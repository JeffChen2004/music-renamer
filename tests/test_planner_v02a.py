from pathlib import Path
from datetime import timezone

from music_renamer_core import (
    DependencyKind,
    RenamePlanner,
    RenameStatus,
    TrackMetadata,
    preflight,
)


class MappingReader:
    def __init__(self, titles: dict[str, str]) -> None:
        self.titles = titles

    def read(self, path: str | Path) -> TrackMetadata:
        return TrackMetadata(title=self.titles[Path(path).name])


def _write(directory: Path, *names: str) -> list[Path]:
    paths = [directory / name for name in names]
    for path in paths:
        path.write_bytes(path.name.encode())
    return paths


def _plan_titles(paths: list[Path], titles: dict[str, str]):
    return RenamePlanner(template="{title}", reader=MappingReader(titles)).plan(paths)


def test_plan_paths_are_absolute_and_survive_cwd_change(
    tmp_path: Path, monkeypatch
) -> None:
    source = _write(tmp_path, "source.opus")[0]
    monkeypatch.chdir(tmp_path)
    plan = _plan_titles([Path("source.opus")], {source.name: "target"})

    assert plan.items[0].source_path.is_absolute()
    assert plan.items[0].destination_path is not None
    assert plan.items[0].destination_path.is_absolute()
    assert plan.plan_id is not None
    assert plan.created_at.tzinfo is timezone.utc
    assert plan.items[0].item_id is not None
    assert plan.items[0].source_identity is not None

    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    assert preflight(plan).is_valid


def test_duplicate_source_is_rejected(tmp_path: Path) -> None:
    source = _write(tmp_path, "source.opus")[0]

    plan = _plan_titles(
        [source, source],
        {source.name: "target"},
    )

    assert all(item.status is RenameStatus.ERROR for item in plan.items)
    assert all(
        "duplicate_source" in {issue.code for issue in item.issues}
        for item in plan.items
    )


def test_unrelated_existing_destination_is_rejected(tmp_path: Path) -> None:
    source, _ = _write(tmp_path, "source.opus", "occupied.opus")

    item = _plan_titles([source], {source.name: "occupied"}).items[0]

    assert item.status is RenameStatus.ERROR
    assert "unrelated_destination_exists" in {
        issue.code for issue in item.issues
    }


def test_unsupported_extension_is_rejected_by_planner(tmp_path: Path) -> None:
    source = _write(tmp_path, "source.mp3")[0]

    item = _plan_titles([source], {source.name: "target"}).items[0]

    assert item.status is RenameStatus.ERROR
    assert "unsupported_extension" in {issue.code for issue in item.issues}


def test_chain_is_legal_dependency(tmp_path: Path) -> None:
    first, second = _write(tmp_path, "A.opus", "B.opus")

    plan = _plan_titles(
        [first, second],
        {first.name: "B", second.name: "C"},
    )

    assert plan.is_safe
    assert [dependency.kind for dependency in plan.dependencies] == [
        DependencyKind.CHAIN
    ]


def test_swap_is_legal_cycle(tmp_path: Path) -> None:
    first, second = _write(tmp_path, "A.opus", "B.opus")

    plan = _plan_titles(
        [first, second],
        {first.name: "B", second.name: "A"},
    )

    assert plan.is_safe
    assert [dependency.kind for dependency in plan.dependencies] == [
        DependencyKind.CYCLE
    ]


def test_three_item_cycle_is_legal(tmp_path: Path) -> None:
    first, second, third = _write(tmp_path, "A.opus", "B.opus", "C.opus")

    plan = _plan_titles(
        [first, second, third],
        {first.name: "B", second.name: "C", third.name: "A"},
    )

    assert plan.is_safe
    assert [dependency.kind for dependency in plan.dependencies] == [
        DependencyKind.CYCLE
    ]


def test_exact_same_filename_is_unchanged(tmp_path: Path) -> None:
    source = _write(tmp_path, "Song.opus")[0]

    plan = _plan_titles([source], {source.name: "Song"})

    assert plan.items[0].status is RenameStatus.UNCHANGED
    assert plan.dependencies == ()


def test_case_only_rename_is_actionable(tmp_path: Path) -> None:
    source = _write(tmp_path, "song.opus")[0]

    plan = _plan_titles([source], {source.name: "Song"})

    assert plan.items[0].status is RenameStatus.READY
    assert plan.items[0].destination_path is not None
    assert plan.items[0].destination_path.name == "Song.opus"
    assert plan.dependencies[0].kind is DependencyKind.CASE_ONLY


def test_case_insensitive_unrelated_collision_is_rejected(tmp_path: Path) -> None:
    source, _ = _write(tmp_path, "source.opus", "target.opus")

    item = _plan_titles([source], {source.name: "TARGET"}).items[0]

    assert item.status is RenameStatus.ERROR
    assert "unrelated_destination_exists" in {
        issue.code for issue in item.issues
    }

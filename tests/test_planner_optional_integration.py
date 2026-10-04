from pathlib import Path

import pytest

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    DependencyKind,
    MetadataNormalizationPipeline,
    RenamePlanner,
    RenameStatus,
    TemplateError,
    TitleCleanupNormalizer,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    TrackMetadata,
)


class MappingReader:
    def __init__(self, metadata_by_name: dict[str, TrackMetadata]) -> None:
        self.metadata_by_name = metadata_by_name

    def read(self, path: str | Path) -> TrackMetadata:
        return self.metadata_by_name[Path(path).name]


def _write(directory: Path, *names: str) -> tuple[Path, ...]:
    paths = tuple(directory / name for name in names)
    for path in paths:
        path.write_bytes(f"source:{path.name}".encode())
    return paths


def _plan_one(
    tmp_path: Path,
    *,
    template: str,
    metadata: TrackMetadata,
    source_name: str = "source.opus",
    normalizer=None,
):
    source = _write(tmp_path, source_name)[0]
    planner = RenamePlanner(
        template,
        reader=MappingReader({source.name: metadata}),
        normalizer=normalizer,
    )
    item = planner.plan([source]).items[0]
    return source, item


@pytest.mark.parametrize(
    ("album", "expected_name"),
    [
        ("Album Name", "arrow (Album Name).opus"),
        (None, "arrow.opus"),
        ("", "arrow.opus"),
    ],
)
def test_optional_album_plans_ready_without_missing_value_warning(
    tmp_path: Path, album: str | None, expected_name: str
) -> None:
    source, item = _plan_one(
        tmp_path,
        template="{title}{% optional %} ({album}){% endoptional %}",
        metadata=TrackMetadata(title="arrow", album=album),
    )

    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / expected_name
    assert item.warnings == ()
    assert item.errors == ()
    assert item.issues == ()
    assert source.read_bytes() == b"source:source.opus"
    assert not item.destination_path.exists()


def test_required_missing_metadata_remains_filename_generation_error(
    tmp_path: Path,
) -> None:
    _, item = _plan_one(
        tmp_path,
        template="{title} - {album}",
        metadata=TrackMetadata(title="arrow"),
    )

    assert item.status is RenameStatus.ERROR
    assert item.destination_path is None
    assert item.errors == ("Missing metadata: album",)
    assert tuple(issue.code for issue in item.issues) == (
        "filename_generation_failed",
    )


@pytest.mark.parametrize(
    ("album", "date", "expected_name"),
    [
        ("Album", "2026", "arrow [Album - 2026].opus"),
        (None, "2026", "arrow.opus"),
        ("Album", None, "arrow.opus"),
        (None, None, "arrow.opus"),
    ],
)
def test_multifield_optional_segment_is_all_or_nothing_in_planner(
    tmp_path: Path,
    album: str | None,
    date: str | None,
    expected_name: str,
) -> None:
    _, item = _plan_one(
        tmp_path,
        template=(
            "{title}{% optional %} [{album} - {date}]{% endoptional %}"
        ),
        metadata=TrackMetadata(title="arrow", album=album, date=date),
    )

    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / expected_name
    assert item.warnings == ()


@pytest.mark.parametrize(
    ("album", "date", "expected_name"),
    [
        ("Album", "2026", "arrow (Album) [2026].opus"),
        ("Album", None, "arrow (Album).opus"),
        (None, "2026", "arrow [2026].opus"),
        (None, None, "arrow.opus"),
    ],
)
def test_multiple_optional_segments_are_independent_in_planner(
    tmp_path: Path,
    album: str | None,
    date: str | None,
    expected_name: str,
) -> None:
    _, item = _plan_one(
        tmp_path,
        template=(
            "{title}"
            "{% optional %} ({album}){% endoptional %}"
            "{% optional %} [{date}]{% endoptional %}"
        ),
        metadata=TrackMetadata(title="arrow", album=album, date=date),
    )

    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / expected_name


def test_optional_and_required_fields_use_effective_metadata(tmp_path: Path) -> None:
    raw_title = "【Official】arrow"
    raw = TrackMetadata(
        title=raw_title,
        artist="GIRLS BAND CRY Channel",
    )
    pipeline = MetadataNormalizationPipeline(
        (
            ArtistAliasNormalizer(
                (
                    ArtistAliasRule(
                        "GIRLS BAND CRY Channel", "TOGENASHI TOGEARI"
                    ),
                )
            ),
            TitleCleanupNormalizer(
                (
                    TitleCleanupRule(
                        TitleCleanupRuleKind.REMOVE_PREFIX, "【Official】"
                    ),
                )
            ),
        )
    )

    _, item = _plan_one(
        tmp_path,
        template="{title}{% optional %} [{artist}]{% endoptional %}",
        metadata=raw,
        normalizer=pipeline,
    )

    assert item.status is RenameStatus.READY
    assert item.destination_path == tmp_path / "arrow [TOGENASHI TOGEARI].opus"
    assert item.metadata is raw
    assert item.effective_metadata == TrackMetadata(
        title="arrow", artist="TOGENASHI TOGEARI"
    )
    assert tuple(change.kind for change in item.transformations) == (
        "artist_alias",
        "title_remove_prefix",
    )


def test_sanitization_runs_after_optional_rendering(tmp_path: Path) -> None:
    _, item = _plan_one(
        tmp_path,
        template="{title}{% optional %} [{album}]{% endoptional %}",
        metadata=TrackMetadata(title="arrow", album="bad?name"),
    )

    assert item.status is RenameStatus.WARNING
    assert item.destination_path == tmp_path / "arrow [bad_name].opus"
    assert item.warnings == ("Filename was adjusted for Windows compatibility",)


def test_optional_omission_collision_remains_duplicate_destination(
    tmp_path: Path,
) -> None:
    first, second = _write(tmp_path, "one.opus", "two.opus")
    reader = MappingReader(
        {
            first.name: TrackMetadata(title="arrow", album=None),
            second.name: TrackMetadata(title="arrow", album=""),
        }
    )

    plan = RenamePlanner(
        "{title}{% optional %} ({album}){% endoptional %}", reader=reader
    ).plan([first, second])

    assert [item.destination_path for item in plan.items] == [
        tmp_path / "arrow.opus",
        tmp_path / "arrow.opus",
    ]
    assert all(item.status is RenameStatus.ERROR for item in plan.items)
    assert all(
        "duplicate_destination" in {issue.code for issue in item.issues}
        for item in plan.items
    )
    assert first.exists() and second.exists()
    assert not (tmp_path / "arrow.opus").exists()


def test_present_and_omitted_optional_segments_do_not_false_collide(
    tmp_path: Path,
) -> None:
    first, second = _write(tmp_path, "one.opus", "two.opus")
    reader = MappingReader(
        {
            first.name: TrackMetadata(title="arrow", album="A"),
            second.name: TrackMetadata(title="arrow"),
        }
    )

    plan = RenamePlanner(
        "{title}{% optional %} ({album}){% endoptional %}", reader=reader
    ).plan([first, second])

    assert [item.status for item in plan.items] == [
        RenameStatus.READY,
        RenameStatus.READY,
    ]
    assert [item.destination_path for item in plan.items] == [
        tmp_path / "arrow (A).opus",
        tmp_path / "arrow.opus",
    ]


@pytest.mark.parametrize("suffix", [".opus", ".m4a", ".OPUS"])
def test_optional_template_preserves_source_extension_exactly(
    tmp_path: Path, suffix: str
) -> None:
    _, item = _plan_one(
        tmp_path,
        template="{title}{% optional %} ({album}){% endoptional %}",
        metadata=TrackMetadata(title="arrow", album="Album"),
        source_name=f"source{suffix}",
    )

    assert item.destination_path == tmp_path / f"arrow (Album){suffix}"


def test_optional_omission_preserves_unchanged_semantics(tmp_path: Path) -> None:
    source, item = _plan_one(
        tmp_path,
        template="{title}{% optional %} ({album}){% endoptional %}",
        metadata=TrackMetadata(title="arrow"),
        source_name="arrow.opus",
    )

    assert item.status is RenameStatus.UNCHANGED
    assert item.destination_path == source
    assert item.warnings == ()
    assert item.errors == ()
    assert item.issues == ()


def test_optional_destination_still_uses_existing_destination_safety(
    tmp_path: Path,
) -> None:
    source, destination = _write(
        tmp_path, "source.opus", "arrow (Album).opus"
    )
    reader = MappingReader(
        {source.name: TrackMetadata(title="arrow", album="Album")}
    )

    item = RenamePlanner(
        "{title}{% optional %} ({album}){% endoptional %}", reader=reader
    ).plan([source]).items[0]

    assert item.status is RenameStatus.ERROR
    assert item.destination_path == destination
    assert "unrelated_destination_exists" in {
        issue.code for issue in item.issues
    }


@pytest.mark.parametrize(
    ("second_title", "expected_kind"),
    [
        ("C", DependencyKind.CHAIN),
        ("A", DependencyKind.CYCLE),
    ],
)
def test_optional_template_preserves_dependency_analysis(
    tmp_path: Path, second_title: str, expected_kind: DependencyKind
) -> None:
    first, second = _write(tmp_path, "A.opus", "B.opus")
    reader = MappingReader(
        {
            first.name: TrackMetadata(title="B"),
            second.name: TrackMetadata(title=second_title),
        }
    )

    plan = RenamePlanner(
        "{title}{% optional %} ({album}){% endoptional %}", reader=reader
    ).plan([first, second])

    assert plan.is_safe
    assert [dependency.kind for dependency in plan.dependencies] == [
        expected_kind
    ]


@pytest.mark.parametrize(
    "template",
    [
        (
            "{title}{% optional %}A{% optional %}{album}"
            "{% endoptional %}{% endoptional %}"
        ),
        "{title}{% optional %}{album}",
        "{title}{% optional %}(Cover){% endoptional %}",
        "{% optional %}{album}{% endoptional %}",
    ],
)
def test_invalid_optional_template_is_rejected_before_planning(
    template: str,
) -> None:
    with pytest.raises(TemplateError):
        RenamePlanner(template, reader=MappingReader({}))

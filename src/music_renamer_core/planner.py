"""Build conflict-aware dry-run rename plans without changing files."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Protocol, Sequence

from .metadata import MetadataReadError, MutagenMetadataReader
from .models import RenamePlan, RenamePlanItem, RenameStatus, TrackMetadata
from .sanitization import sanitize_windows_stem
from .templates import FilenameTemplate, TemplateError


class MetadataReader(Protocol):
    def read(self, path: str | Path) -> TrackMetadata: ...


class RenamePlanner:
    def __init__(
        self,
        template: str = "{artist} - {title}",
        *,
        reader: MetadataReader | None = None,
    ) -> None:
        self.template = FilenameTemplate(template)
        self.reader = reader or MutagenMetadataReader()

    def plan(self, paths: Sequence[str | Path]) -> RenamePlan:
        items = [self._plan_one(Path(path)) for path in paths]

        destinations: dict[str, list[int]] = defaultdict(list)
        for index, item in enumerate(items):
            if item.destination_path is not None:
                destinations[self._path_key(item.destination_path)].append(index)

        for indices in destinations.values():
            if len(indices) < 2:
                continue
            for index in indices:
                item = items[index]
                error = "Duplicate destination within this rename plan"
                items[index] = replace(
                    item,
                    status=RenameStatus.ERROR,
                    errors=(*item.errors, error),
                )

        return RenamePlan(tuple(items))

    def _plan_one(self, source: Path) -> RenamePlanItem:
        try:
            metadata = self.reader.read(source)
        except (MetadataReadError, OSError, ValueError) as exc:
            return RenamePlanItem(
                source_path=source,
                destination_path=None,
                metadata=None,
                status=RenameStatus.ERROR,
                errors=(str(exc),),
            )

        try:
            rendered_stem = self.template.render(metadata)
            sanitized_stem = sanitize_windows_stem(rendered_stem)
        except (TemplateError, ValueError) as exc:
            return RenamePlanItem(
                source_path=source,
                destination_path=None,
                metadata=metadata,
                status=RenameStatus.ERROR,
                errors=(str(exc),),
            )

        destination = source.with_name(sanitized_stem + source.suffix)
        warnings: tuple[str, ...] = ()
        if sanitized_stem != rendered_stem:
            warnings = ("Filename was adjusted for Windows compatibility",)

        if self._path_key(destination) == self._path_key(source):
            return RenamePlanItem(
                source_path=source,
                destination_path=destination,
                metadata=metadata,
                status=RenameStatus.UNCHANGED,
                warnings=warnings,
            )

        if destination.exists():
            return RenamePlanItem(
                source_path=source,
                destination_path=destination,
                metadata=metadata,
                status=RenameStatus.ERROR,
                warnings=warnings,
                errors=("Destination file already exists",),
            )

        status = RenameStatus.WARNING if warnings else RenameStatus.READY
        return RenamePlanItem(
            source_path=source,
            destination_path=destination,
            metadata=metadata,
            status=status,
            warnings=warnings,
        )

    @staticmethod
    def _path_key(path: Path) -> str:
        # Windows destination comparisons are case-insensitive.
        return str(path.absolute()).casefold()


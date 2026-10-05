"""Build identity-aware dry-run rename plans without changing files."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Protocol, Sequence
from uuid import UUID

from .context_resolution import (
    IdentityTemplateContextResolver,
    TemplateContextResolution,
    TemplateContextResolver,
)
from .extraction import ExtractionError
from .identity import (
    FileIdentityError,
    capture_file_identity,
    identities_match,
    physical_identity_key,
)
from .metadata import MetadataReadError, MutagenMetadataReader
from .models import (
    DependencyKind,
    FileIdentitySnapshot,
    MetadataResolution,
    RenameDependency,
    RenamePlan,
    RenamePlanItem,
    RenameStatus,
    TrackMetadata,
    ValidationIssue,
)
from .normalization import (
    IdentityMetadataNormalizer,
    MetadataNormalizationError,
    MetadataNormalizer,
)
from .pathing import (
    absolute_path,
    exact_path_key,
    find_windows_equivalent_entry,
    windows_path_key,
)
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
        normalizer: MetadataNormalizer | None = None,
        context_resolver: TemplateContextResolver | None = None,
    ) -> None:
        self.template = FilenameTemplate(template)
        self.reader = reader or MutagenMetadataReader()
        self.normalizer = normalizer or IdentityMetadataNormalizer()
        self.context_resolver = (
            IdentityTemplateContextResolver() if context_resolver is None else context_resolver
        )

    def plan(self, paths: Sequence[str | Path]) -> RenamePlan:
        items = [self._plan_one(absolute_path(path)) for path in paths]
        items = self._validate_sources(items)
        items = self._validate_destinations(items)
        dependencies = self._analyze_dependencies(items)
        return RenamePlan(tuple(items), dependencies=dependencies)

    def _plan_one(self, source: Path) -> RenamePlanItem:
        if source.suffix.lower() not in {".opus", ".m4a"}:
            return self._error_item(
                source,
                "unsupported_extension",
                f"Unsupported audio format {source.suffix!r}; expected .opus or .m4a",
                source,
            )
        try:
            identity_before = capture_file_identity(source)
        except FileIdentityError as exc:
            return self._error_item(source, exc.code, str(exc), exc.path)

        try:
            metadata = self.reader.read(source)
        except (MetadataReadError, OSError, ValueError) as exc:
            return self._error_item(
                source,
                "metadata_read_failed",
                str(exc),
                source,
                source_identity=identity_before,
            )

        try:
            identity_after = capture_file_identity(source)
        except FileIdentityError as exc:
            return self._error_item(
                source,
                exc.code,
                str(exc),
                exc.path,
                metadata=metadata,
                source_identity=identity_before,
            )

        if not identities_match(identity_before, identity_after):
            return self._error_item(
                source,
                "source_changed_during_metadata_read",
                f"Source changed while metadata was being read: {source}",
                source,
                metadata=metadata,
                source_identity=identity_before,
            )

        try:
            resolution = self.normalizer.resolve(metadata)
            if resolution.raw_metadata is not metadata:
                raise ValueError(
                    "Metadata normalizer did not preserve the reader metadata as raw"
                )
        except MetadataNormalizationError as exc:
            return self._error_item(
                source,
                exc.code,
                str(exc),
                source,
                metadata=metadata,
                source_identity=identity_after,
            )
        except ValueError as exc:
            return self._error_item(
                source,
                "metadata_normalization_failed",
                str(exc),
                source,
                metadata=metadata,
                source_identity=identity_after,
            )

        try:
            context_resolution = self.context_resolver.resolve(resolution)
            if not isinstance(context_resolution, TemplateContextResolution):
                raise TypeError("Context resolver must return TemplateContextResolution")
            if context_resolution.metadata_resolution.raw_metadata is not metadata:
                raise ValueError("Context resolver did not preserve the reader metadata as raw")
        except ExtractionError as exc:
            return self._error_item(
                source, exc.code,
                f"Extraction failed: {exc}; rules={exc.rule_ids}; field={exc.field_name}",
                source, metadata=metadata, source_identity=identity_after,
                resolution=resolution,
            )
        except (TypeError, ValueError) as exc:
            return self._error_item(
                source, "template_context_resolution_failed", str(exc), source,
                metadata=metadata, source_identity=identity_after, resolution=resolution,
            )

        resolution = context_resolution.metadata_resolution
        try:
            rendered_stem = self.template.render_context(context_resolution.context)
            sanitized_stem = sanitize_windows_stem(rendered_stem)
        except (TemplateError, ValueError) as exc:
            return self._error_item(
                source,
                "filename_generation_failed",
                str(exc),
                source,
                metadata=metadata,
                source_identity=identity_after,
                resolution=resolution,
                context_resolution=context_resolution,
            )

        destination = absolute_path(source.with_name(sanitized_stem + source.suffix))
        warnings: tuple[str, ...] = ()
        if sanitized_stem != rendered_stem:
            warnings = ("Filename was adjusted for Windows compatibility",)

        if exact_path_key(destination) == exact_path_key(source):
            return RenamePlanItem(
                source_path=source,
                destination_path=destination,
                metadata=metadata,
                status=RenameStatus.UNCHANGED,
                source_identity=identity_after,
                resolution=resolution,
                warnings=warnings,
                context_resolution=context_resolution,
            )

        status = RenameStatus.WARNING if warnings else RenameStatus.READY
        return RenamePlanItem(
            source_path=source,
            destination_path=destination,
            metadata=metadata,
            status=status,
            source_identity=identity_after,
            resolution=resolution,
            warnings=warnings,
            context_resolution=context_resolution,
        )

    def _validate_sources(self, items: list[RenamePlanItem]) -> list[RenamePlanItem]:
        source_paths: dict[str, list[int]] = defaultdict(list)
        for index, item in enumerate(items):
            source_paths[windows_path_key(item.source_path)].append(index)

        for indices in source_paths.values():
            if len(indices) > 1:
                for index in indices:
                    items[index] = self._add_error(
                        items[index],
                        "duplicate_source",
                        "Source appears more than once in this rename plan",
                        items[index].source_path,
                    )

        physical_sources: dict[tuple[int, int], list[int]] = defaultdict(list)
        for index, item in enumerate(items):
            if item.source_identity is None:
                continue
            key = physical_identity_key(item.source_identity)
            if key is not None:
                physical_sources[key].append(index)

        for indices in physical_sources.values():
            distinct_paths = {
                windows_path_key(items[index].source_path) for index in indices
            }
            if len(distinct_paths) < 2:
                continue
            for index in indices:
                items[index] = self._add_error(
                    items[index],
                    "duplicate_physical_source",
                    "Different source paths refer to the same physical file",
                    items[index].source_path,
                )
        return items

    def _validate_destinations(
        self, items: list[RenamePlanItem]
    ) -> list[RenamePlanItem]:
        actionable = {
            index
            for index, item in enumerate(items)
            if item.status in (RenameStatus.READY, RenameStatus.WARNING)
            and item.destination_path is not None
        }

        destinations: dict[str, list[int]] = defaultdict(list)
        for index in actionable:
            destination = items[index].destination_path
            assert destination is not None
            destinations[windows_path_key(destination)].append(index)

        for indices in destinations.values():
            if len(indices) < 2:
                continue
            for index in indices:
                items[index] = self._add_error(
                    items[index],
                    "duplicate_destination",
                    "Duplicate destination within this rename plan",
                    items[index].destination_path,
                )

        actionable = {
            index
            for index in actionable
            if items[index].status is not RenameStatus.ERROR
        }
        actionable_sources = {
            windows_path_key(items[index].source_path): index for index in actionable
        }

        for index in actionable:
            item = items[index]
            destination = item.destination_path
            assert destination is not None
            if windows_path_key(destination) in actionable_sources:
                continue
            try:
                existing = find_windows_equivalent_entry(destination)
            except OSError as exc:
                items[index] = self._add_error(
                    item,
                    "destination_check_failed",
                    f"Unable to inspect destination {destination}: {exc}",
                    destination,
                )
                continue
            if existing is not None:
                items[index] = self._add_error(
                    item,
                    "unrelated_destination_exists",
                    "Destination file already exists",
                    existing,
                )
        return items

    def _analyze_dependencies(
        self, items: list[RenamePlanItem]
    ) -> tuple[RenameDependency, ...]:
        actionable = [
            item
            for item in items
            if item.status in (RenameStatus.READY, RenameStatus.WARNING)
            and item.destination_path is not None
        ]
        source_by_key = {
            windows_path_key(item.source_path): item for item in actionable
        }
        outgoing: dict[UUID, UUID] = {}
        adjacency: dict[UUID, set[UUID]] = {
            item.item_id: set() for item in actionable
        }

        for item in actionable:
            assert item.destination_path is not None
            target = source_by_key.get(windows_path_key(item.destination_path))
            if target is None:
                continue
            outgoing[item.item_id] = target.item_id
            if target.item_id != item.item_id:
                adjacency[item.item_id].add(target.item_id)
                adjacency[target.item_id].add(item.item_id)

        order = {item.item_id: index for index, item in enumerate(actionable)}
        remaining = set(order)
        groups: list[RenameDependency] = []
        while remaining:
            start = min(remaining, key=order.__getitem__)
            stack = [start]
            component: set[UUID] = set()
            while stack:
                current = stack.pop()
                if current in component:
                    continue
                component.add(current)
                stack.extend(adjacency[current] - component)
            remaining -= component

            item_ids = tuple(sorted(component, key=order.__getitem__))
            if len(component) == 1 and outgoing.get(start) == start:
                kind = DependencyKind.CASE_ONLY
            elif all(item_id not in outgoing for item_id in component):
                kind = DependencyKind.INDEPENDENT
            elif all(outgoing.get(item_id) in component for item_id in component):
                kind = DependencyKind.CYCLE
            else:
                kind = DependencyKind.CHAIN
            groups.append(RenameDependency(kind=kind, item_ids=item_ids))
        return tuple(groups)

    @staticmethod
    def _error_item(
        source: Path,
        code: str,
        message: str,
        path: Path,
        *,
        metadata: TrackMetadata | None = None,
        source_identity: FileIdentitySnapshot | None = None,
        resolution: MetadataResolution | None = None,
        context_resolution: TemplateContextResolution | None = None,
    ) -> RenamePlanItem:
        item = RenamePlanItem(
            source_path=source,
            destination_path=None,
            metadata=metadata,
            status=RenameStatus.ERROR,
            source_identity=source_identity,
            resolution=resolution,
            context_resolution=context_resolution,
        )
        return RenamePlanner._add_error(item, code, message, path)

    @staticmethod
    def _add_error(
        item: RenamePlanItem, code: str, message: str, path: Path | None
    ) -> RenamePlanItem:
        issue = ValidationIssue(
            code=code,
            message=message,
            path=path,
            item_id=item.item_id,
        )
        return replace(
            item,
            status=RenameStatus.ERROR,
            errors=(*item.errors, message),
            issues=(*item.issues, issue),
        )

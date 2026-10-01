"""Deterministic metadata normalization that preserves raw logical values."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import Protocol, Sequence
from unicodedata import normalize

from .models import MetadataResolution, MetadataTransformation, TrackMetadata


@dataclass(frozen=True, slots=True)
class ArtistAliasRule:
    source: str
    target: str


@dataclass(frozen=True, slots=True)
class ArtistAliasRuleValidationIssue:
    code: str
    message: str
    rule_index: int | None = None


@dataclass(frozen=True, slots=True)
class ArtistAliasRuleValidationResult:
    is_valid: bool
    normalized_rules: tuple[ArtistAliasRule, ...]
    issues: tuple[ArtistAliasRuleValidationIssue, ...]


class ArtistAliasRuleSetError(ValueError):
    def __init__(self, issues: tuple[ArtistAliasRuleValidationIssue, ...]) -> None:
        self.issues = issues
        super().__init__("; ".join(issue.message for issue in issues))


class MetadataNormalizationError(ValueError):
    """A known normalization failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class TitleCleanupRuleKind(str, Enum):
    REMOVE_PREFIX = "remove_prefix"
    REMOVE_SUFFIX = "remove_suffix"


@dataclass(frozen=True, slots=True)
class TitleCleanupRule:
    kind: TitleCleanupRuleKind
    text: str


@dataclass(frozen=True, slots=True)
class TitleCleanupRuleValidationIssue:
    code: str
    message: str
    rule_index: int | None = None


@dataclass(frozen=True, slots=True)
class TitleCleanupRuleValidationResult:
    is_valid: bool
    normalized_rules: tuple[TitleCleanupRule, ...]
    issues: tuple[TitleCleanupRuleValidationIssue, ...]


class TitleCleanupRuleSetError(ValueError):
    def __init__(self, issues: tuple[TitleCleanupRuleValidationIssue, ...]) -> None:
        self.issues = issues
        super().__init__("; ".join(issue.message for issue in issues))


class MetadataNormalizer(Protocol):
    def resolve(self, metadata: TrackMetadata) -> MetadataResolution: ...


def _nfc(value: str) -> str:
    return normalize("NFC", value)


def _cycle_paths(mapping: dict[str, str]) -> tuple[tuple[str, ...], ...]:
    visited: set[str] = set()
    cycles: list[tuple[str, ...]] = []
    for start in mapping:
        if start in visited:
            continue
        path: list[str] = []
        positions: dict[str, int] = {}
        current = start
        while current in mapping and current not in visited:
            if current in positions:
                cycle = tuple(path[positions[current] :])
                cycles.append(cycle)
                break
            positions[current] = len(path)
            path.append(current)
            current = mapping[current]
        visited.update(path)
    return tuple(cycles)


def validate_artist_alias_rules(
    rules: Sequence[ArtistAliasRule],
) -> ArtistAliasRuleValidationResult:
    """Normalize and validate one complete single-hop artist alias rule set."""

    normalized = tuple(
        ArtistAliasRule(_nfc(rule.source), _nfc(rule.target)) for rule in rules
    )
    issues: list[ArtistAliasRuleValidationIssue] = []
    mapping: dict[str, str] = {}
    source_indices: dict[str, int] = {}

    for index, rule in enumerate(normalized):
        if rule.source == "":
            issues.append(
                ArtistAliasRuleValidationIssue(
                    "empty_source",
                    "Artist alias source must not be empty",
                    index,
                )
            )
            continue
        if rule.target == "":
            issues.append(
                ArtistAliasRuleValidationIssue(
                    "empty_target",
                    "Artist alias target must not be empty",
                    index,
                )
            )
            continue
        if rule.source == rule.target:
            issues.append(
                ArtistAliasRuleValidationIssue(
                    "self_alias",
                    f"Artist alias source and target are identical: {rule.source!r}",
                    index,
                )
            )
            continue

        previous_target = mapping.get(rule.source)
        if previous_target is not None and previous_target != rule.target:
            issues.append(
                ArtistAliasRuleValidationIssue(
                    "duplicate_source",
                    "Artist alias source maps to conflicting targets: "
                    f"{rule.source!r}",
                    index,
                )
            )
            continue
        if previous_target is None:
            mapping[rule.source] = rule.target
            source_indices[rule.source] = index

    cycles = _cycle_paths(mapping)
    cycle_nodes = {node for cycle in cycles for node in cycle}
    for cycle in cycles:
        display = " -> ".join((*cycle, cycle[0]))
        issues.append(
            ArtistAliasRuleValidationIssue(
                "alias_cycle",
                f"Artist alias cycle is not allowed: {display}",
                source_indices[cycle[0]],
            )
        )

    for source, target in mapping.items():
        if (
            target in mapping
            and source not in cycle_nodes
            and target not in cycle_nodes
        ):
            issues.append(
                ArtistAliasRuleValidationIssue(
                    "alias_chain",
                    "Artist alias chaining is not allowed: "
                    f"{source} -> {target} -> {mapping[target]}",
                    source_indices[source],
                )
            )

    issue_tuple = tuple(issues)
    return ArtistAliasRuleValidationResult(
        is_valid=not issue_tuple,
        normalized_rules=normalized if not issue_tuple else (),
        issues=issue_tuple,
    )


def validate_title_cleanup_rules(
    rules: Sequence[TitleCleanupRule],
) -> TitleCleanupRuleValidationResult:
    """Normalize and validate ordered deterministic title cleanup rules."""

    normalized = tuple(
        TitleCleanupRule(rule.kind, _nfc(rule.text)) for rule in rules
    )
    issues: list[TitleCleanupRuleValidationIssue] = []
    seen: set[tuple[TitleCleanupRuleKind, str]] = set()

    for index, rule in enumerate(normalized):
        if rule.text == "":
            issues.append(
                TitleCleanupRuleValidationIssue(
                    "empty_text",
                    "Title cleanup rule text must not be empty",
                    index,
                )
            )
            continue
        if rule.text.isspace():
            issues.append(
                TitleCleanupRuleValidationIssue(
                    "whitespace_text",
                    "Title cleanup rule text must not contain only whitespace",
                    index,
                )
            )
            continue

        key = (rule.kind, rule.text)
        if key in seen:
            issues.append(
                TitleCleanupRuleValidationIssue(
                    "duplicate_rule",
                    "Duplicate title cleanup rule: "
                    f"{rule.kind.value}:{rule.text}",
                    index,
                )
            )
            continue
        seen.add(key)

    issue_tuple = tuple(issues)
    return TitleCleanupRuleValidationResult(
        is_valid=not issue_tuple,
        normalized_rules=normalized if not issue_tuple else (),
        issues=issue_tuple,
    )


class IdentityMetadataNormalizer:
    def resolve(self, metadata: TrackMetadata) -> MetadataResolution:
        return MetadataResolution(metadata, metadata)


class ArtistAliasNormalizer:
    def __init__(self, rules: Sequence[ArtistAliasRule] = ()) -> None:
        validation = validate_artist_alias_rules(rules)
        if not validation.is_valid:
            raise ArtistAliasRuleSetError(validation.issues)
        self.rules = validation.normalized_rules
        self._targets = {rule.source: rule.target for rule in self.rules}

    def resolve(self, metadata: TrackMetadata) -> MetadataResolution:
        artist = metadata.artist
        if artist is None:
            return MetadataResolution(metadata, metadata)

        rule_key = _nfc(artist)
        target = self._targets.get(rule_key)
        if target is None:
            return MetadataResolution(metadata, metadata)

        effective = replace(metadata, artist=target)
        transformation = MetadataTransformation(
            field="artist",
            before=artist,
            after=target,
            kind="artist_alias",
            rule_key=rule_key,
        )
        return MetadataResolution(metadata, effective, (transformation,))


class TitleCleanupNormalizer:
    def __init__(self, rules: Sequence[TitleCleanupRule] = ()) -> None:
        validation = validate_title_cleanup_rules(rules)
        if not validation.is_valid:
            raise TitleCleanupRuleSetError(validation.issues)
        self.rules = validation.normalized_rules

    def resolve(self, metadata: TrackMetadata) -> MetadataResolution:
        title = metadata.title
        if title is None or not self.rules:
            return MetadataResolution(metadata, metadata)

        current = title
        transformations: list[MetadataTransformation] = []
        for rule in self.rules:
            comparable = _nfc(current)
            if (
                rule.kind is TitleCleanupRuleKind.REMOVE_PREFIX
                and comparable.startswith(rule.text)
            ):
                after = comparable[len(rule.text) :]
                transformation_kind = "title_remove_prefix"
            elif (
                rule.kind is TitleCleanupRuleKind.REMOVE_SUFFIX
                and comparable.endswith(rule.text)
            ):
                after = comparable[: -len(rule.text)]
                transformation_kind = "title_remove_suffix"
            else:
                continue

            transformations.append(
                MetadataTransformation(
                    field="title",
                    before=current,
                    after=after,
                    kind=transformation_kind,
                    rule_key=f"{rule.kind.value}:{rule.text}",
                )
            )
            current = after

        if not transformations:
            return MetadataResolution(metadata, metadata)
        if current == "" or current.isspace():
            raise MetadataNormalizationError(
                "normalized_title_empty",
                "Title cleanup produced an empty or whitespace-only title",
            )

        effective = replace(metadata, title=current)
        return MetadataResolution(
            metadata,
            effective,
            tuple(transformations),
        )


class MetadataNormalizationPipeline:
    def __init__(self, normalizers: Sequence[MetadataNormalizer] = ()) -> None:
        self.normalizers = tuple(normalizers)

    def resolve(self, metadata: TrackMetadata) -> MetadataResolution:
        current = metadata
        transformations: list[MetadataTransformation] = []
        for normalizer in self.normalizers:
            resolution = normalizer.resolve(current)
            if resolution.raw_metadata is not current:
                raise ValueError(
                    "A normalization pipeline step did not preserve its input as raw metadata"
                )
            current = resolution.effective_metadata
            transformations.extend(resolution.transformations)
        return MetadataResolution(metadata, current, tuple(transformations))

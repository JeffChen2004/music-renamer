"""Deterministic proposal merging and opt-in structural extraction rules.

Rules inspect one normalization-after/extraction-before title snapshot. They
do not receive metadata, other rules' outputs, rendering, or filesystem state.
"""

from dataclasses import dataclass, fields, is_dataclass, replace
from enum import Enum
from typing import Protocol

from .context_resolution import (
    DerivedFieldTrace,
    IdentityTemplateContextResolver,
    TemplateContextResolution,
)
from .models import MetadataResolution, MetadataTransformation
from .templates import (
    TEMPLATE_FIELD_DEFINITIONS,
    DerivedTemplateFields,
    TemplateContext,
    TemplateFieldSource,
)


class ExtractionError(ValueError):
    """Structured contract/conflict failure; no partial resolution is returned."""

    def __init__(
        self, code: str, message: str, *, rule_ids: tuple[str, ...] = (),
        field_name: str | None = None,
    ) -> None:
        self.code = code
        self.rule_ids = rule_ids
        self.field_name = field_name
        super().__init__(message)


_DERIVED = {
    item.name: item for item in TEMPLATE_FIELD_DEFINITIONS
    if item.source is TemplateFieldSource.DERIVED
}


def _text(value: object, name: str, *, semantic: bool = False) -> None:
    if not isinstance(value, str) or not value or value.isspace():
        raise ExtractionError("invalid_extraction_proposal", f"{name} must be non-empty text")
    if semantic and any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ExtractionError("invalid_extraction_proposal", f"{name} contains control characters")


@dataclass(frozen=True, slots=True)
class DerivedValueProposal:
    field_name: str
    value: str

    def __post_init__(self) -> None:
        _text(self.field_name, "field_name")
        definition = _DERIVED.get(self.field_name)
        if definition is None:
            raise ExtractionError(
                "invalid_extraction_proposal", "field must be registered as derived",
                field_name=self.field_name,
            )
        try:
            # Use the authoritative semantic value invariant without normalization.
            DerivedTemplateFields(**{definition.attribute: self.value})
            _text(self.value, "value", semantic=True)
        except (TypeError, ValueError) as error:
            raise ExtractionError(
                "invalid_extraction_proposal", "invalid derived value",
                field_name=self.field_name,
            ) from error


@dataclass(frozen=True, slots=True)
class ExtractionProposal:
    """A matched rule's output; title=None means no title proposal.

    derived is canonicalized to catalog order, giving each rule a fixed target
    field order. Duplicate targets are rejected even when their values agree.
    An empty matched proposal is allowed; None from a rule means no match.
    """

    rule_id: str
    extraction_kind: str
    source_value: str
    title: str | None = None
    derived: tuple[DerivedValueProposal, ...] = ()

    def __post_init__(self) -> None:
        try:
            _text(self.rule_id, "rule_id")
            _text(self.extraction_kind, "extraction_kind")
            _text(self.source_value, "source_value")
            if self.title is not None:
                _text(self.title, "title", semantic=True)
            if not isinstance(self.derived, tuple):
                raise ExtractionError("invalid_extraction_proposal", "derived must be a tuple")
            seen: set[str] = set()
            for item in self.derived:
                if not isinstance(item, DerivedValueProposal):
                    raise ExtractionError("invalid_extraction_proposal", "invalid derived proposal type")
                if item.field_name in seen:
                    raise ExtractionError(
                        "invalid_extraction_proposal", "duplicate derived target",
                        field_name=item.field_name,
                    )
                seen.add(item.field_name)
            order = {name: index for index, name in enumerate(_DERIVED)}
            object.__setattr__(self, "derived", tuple(sorted(self.derived, key=lambda item: order[item.field_name])))
        except ExtractionError as error:
            raise ExtractionError(
                error.code, str(error),
                rule_ids=(self.rule_id,) if isinstance(self.rule_id, str) else (),
                field_name=error.field_name,
            ) from error


class TitleExtractionRule(Protocol):
    """Implementations must be frozen dataclasses with immutable config.

    propose must be pure and deterministic. A read-only rule_id is unique
    within a resolver; None denotes no match.
    """

    @property
    def rule_id(self) -> str: ...

    def propose(self, source_title: str) -> ExtractionProposal | None: ...


def _validate_concrete_rule_id(rule_id: str) -> None:
    try:
        _text(rule_id, "rule_id")
    except ExtractionError as error:
        raise ExtractionError(
            "invalid_extraction_rule", "rule_id must be stable non-empty text",
            rule_ids=(rule_id,) if isinstance(rule_id, str) else (),
        ) from error


@dataclass(frozen=True, slots=True)
class JapaneseQuotedTitleRule:
    """Match exactly artist「title」 with one quote pair ending the source.

    Captures are preserved verbatim, including legal surrounding whitespace.
    Invalid semantic captures raise a proposal error; ambiguous structures
    return None. Only title and title_artist are proposed, never artist metadata.
    """

    rule_id: str

    def __post_init__(self) -> None:
        _validate_concrete_rule_id(self.rule_id)

    def propose(self, source_title: str) -> ExtractionProposal | None:
        if not isinstance(source_title, str):
            raise ExtractionError(
                "invalid_extraction_proposal", "source_title must be str",
                rule_ids=(self.rule_id,),
            )
        if (
            source_title.count("「") != 1 or source_title.count("」") != 1
            or not source_title.endswith("」")
        ):
            return None
        artist, _, quoted = source_title.partition("「")
        return ExtractionProposal(
            self.rule_id, "artist_quoted_title", source_title, quoted[:-1],
            (DerivedValueProposal("title_artist", artist),),
        )


@dataclass(frozen=True, slots=True)
class TitleSlashArtistRule:
    """Match title + one ASCII space + ⧸ + one ASCII space + artist.

    Extra whitespace directly beside the delimiter is not accepted. Captures
    are otherwise preserved verbatim; no slash lookalikes or other separators
    are interpreted. Semantic capture validation belongs to proposal models.
    """

    rule_id: str

    def __post_init__(self) -> None:
        _validate_concrete_rule_id(self.rule_id)

    def propose(self, source_title: str) -> ExtractionProposal | None:
        if not isinstance(source_title, str):
            raise ExtractionError(
                "invalid_extraction_proposal", "source_title must be str",
                rule_ids=(self.rule_id,),
            )
        if source_title.count("⧸") != 1 or " ⧸ " not in source_title:
            return None
        title, _, artist = source_title.partition(" ⧸ ")
        if (title and title[-1].isspace()) or (artist and artist[0].isspace()):
            return None
        return ExtractionProposal(
            self.rule_id, "title_slash_artist", source_title, title,
            (DerivedValueProposal("title_artist", artist),),
        )


@dataclass(frozen=True, slots=True)
class ExactCoverSuffixRule:
    """Match a verbatim title followed by exactly one ASCII space and (Cover).

    This rule is only active when explicitly supplied to a resolver. Repeated
    trailing Cover markers and extra delimiter whitespace are structural
    no-matches. Empty/blank or control-containing captures are proposal errors,
    just as for the quoted/slash rules. No trimming or repeated stripping occurs.
    Only title and version are proposed; artist metadata is never inferred.
    """

    rule_id: str

    def __post_init__(self) -> None:
        _validate_concrete_rule_id(self.rule_id)

    def propose(self, source_title: str) -> ExtractionProposal | None:
        if not isinstance(source_title, str):
            raise ExtractionError(
                "invalid_extraction_proposal", "source_title must be str",
                rule_ids=(self.rule_id,),
            )
        suffix = " (Cover)"
        if not source_title.endswith(suffix):
            return None
        title = source_title[:-len(suffix)]
        if title == "(Cover)" or title.endswith(suffix):
            return None
        # Validate semantic captures before classifying extra delimiter space;
        # this must not silently accept an empty title or hide control characters.
        proposal = ExtractionProposal(
            self.rule_id, "exact_cover_suffix", source_title, title,
            (DerivedValueProposal("version", "Cover"),),
        )
        if title[-1].isspace():
            return None
        return proposal


def _immutable_config(value: object, ancestors: frozenset[int] = frozenset()) -> bool:
    if value is None or type(value) in (str, bool, int, float, bytes):
        return True
    if id(value) in ancestors:
        return False
    ancestors = ancestors | {id(value)}
    if isinstance(value, (tuple, frozenset)):
        return all(_immutable_config(item, ancestors) for item in value)
    if isinstance(value, Enum):
        return _immutable_config(value.value, ancestors)
    if not isinstance(value, type) and is_dataclass(value):
        if not value.__dataclass_params__.frozen:
            return False
        return all(_immutable_config(getattr(value, item.name), ancestors) for item in fields(value))
    return False


@dataclass(frozen=True, slots=True)
class RuleBasedTemplateContextResolver:
    """Collect all proposals before merging; order is never priority.

    Missing/blank effective titles cannot be extracted and use identity output.
    Rule configuration is structurally validated, but Python cannot prove a
    rule method's purity or determinism; producers must honor that contract.
    """

    rules: tuple[TitleExtractionRule, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.rules, tuple):
            raise ExtractionError("invalid_extraction_rule", "rules must be an ordered tuple")
        seen: set[str] = set()
        for rule in self.rules:
            rule_id = getattr(rule, "rule_id", None)
            ids = (rule_id,) if isinstance(rule_id, str) else ()
            if (
                not is_dataclass(rule) or isinstance(rule, type)
                or not _immutable_config(rule)
                or not callable(getattr(rule, "propose", None))
                or not isinstance(rule_id, str) or not rule_id or rule_id.isspace()
                or rule_id in seen
            ):
                raise ExtractionError("invalid_extraction_rule", "invalid or duplicate extraction rule", rule_ids=ids)
            seen.add(rule_id)

    def resolve(self, resolution: MetadataResolution) -> TemplateContextResolution:
        if not isinstance(resolution, MetadataResolution):
            raise TypeError("resolution must be MetadataResolution")
        source = resolution.effective_metadata.title
        if not self.rules or source is None or source == "" or source.isspace():
            return IdentityTemplateContextResolver().resolve(resolution)
        proposals: list[ExtractionProposal] = []
        for rule in self.rules:
            try:
                proposal = rule.propose(source)
                if proposal is None:
                    continue
                if not isinstance(proposal, ExtractionProposal):
                    raise ValueError("rule must return ExtractionProposal or None")
                if proposal.rule_id != rule.rule_id or proposal.source_value != source:
                    raise ValueError("proposal attribution/source does not match the rule input")
            except Exception as error:
                raise ExtractionError(
                    "invalid_extraction_proposal", "rule produced an invalid proposal",
                    rule_ids=(rule.rule_id,),
                    field_name=error.field_name if isinstance(error, ExtractionError) else None,
                ) from error
            proposals.append(proposal)

        title_proposals = [item for item in proposals if item.title is not None]
        if len({item.title for item in title_proposals}) > 1:
            raise ExtractionError(
                "conflicting_extracted_title", "title proposals disagree",
                rule_ids=tuple(item.rule_id for item in title_proposals), field_name="title",
            )
        values: dict[str, str] = {}
        contributors: dict[str, list[str]] = {}
        traces: list[DerivedFieldTrace] = []
        for proposal in proposals:
            for item in proposal.derived:
                if item.field_name in values and values[item.field_name] != item.value:
                    raise ExtractionError(
                        "conflicting_derived_field", "derived proposals disagree",
                        rule_ids=tuple(contributors[item.field_name]) + (proposal.rule_id,),
                        field_name=item.field_name,
                    )
                values[item.field_name] = item.value
                contributors.setdefault(item.field_name, []).append(proposal.rule_id)
                traces.append(DerivedFieldTrace(
                    item.field_name, item.value, proposal.rule_id,
                    proposal.extraction_kind, "title", source,
                ))
        final = resolution
        title = title_proposals[0].title if title_proposals else source
        if title != source:
            transformation = MetadataTransformation(
                field="title", before=source, after=title, kind="title_extraction",
                rule_key=title_proposals[0].rule_id if len(title_proposals) == 1 else None,
            )
            final = MetadataResolution(
                resolution.raw_metadata, replace(resolution.effective_metadata, title=title),
                resolution.transformations + (transformation,),
            )
        derived = DerivedTemplateFields(**{_DERIVED[name].attribute: value for name, value in values.items()})
        return TemplateContextResolution(final, TemplateContext(final.effective_metadata, derived), tuple(traces))

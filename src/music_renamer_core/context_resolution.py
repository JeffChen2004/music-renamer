"""Immutable template provenance contracts, without extraction behavior.

Main metadata changes belong to MetadataTransformation; DerivedFieldTrace
describes only derived values. Producers must supply the effective title read
before extraction as source_value, not reconstruct it from raw metadata.
"""

from dataclasses import dataclass
from typing import Protocol

from .models import MetadataResolution
from .templates import (
    TEMPLATE_FIELD_DEFINITIONS,
    DerivedTemplateFields,
    TemplateContext,
    TemplateFieldSource,
)


_DERIVED_DEFINITIONS = {
    definition.name: definition
    for definition in TEMPLATE_FIELD_DEFINITIONS
    if definition.source is TemplateFieldSource.DERIVED
}


def _require_text(name: str, value: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str")
    if not value or value.isspace():
        raise ValueError(f"{name} must not be empty or whitespace-only")


@dataclass(frozen=True, slots=True)
class DerivedFieldTrace:
    """One producer's evidence for a registered derived value.

    rule_id is a stable producer-supplied identifier. extraction_kind remains
    an open, non-empty string, rather than a premature rule taxonomy.
    source_value is the effective title at extraction time; it can differ from
    the final title after a future producer records metadata transformations.
    No text is trimmed, normalized, or sanitized here.
    """

    field_name: str
    value: str
    rule_id: str
    extraction_kind: str
    source_field: str
    source_value: str

    def __post_init__(self) -> None:
        _require_text("field_name", self.field_name)
        definition = _DERIVED_DEFINITIONS.get(self.field_name)
        if definition is None:
            raise ValueError("field_name must identify a registered derived field")
        _require_text("value", self.value)
        # Reuse the authoritative derived model's value invariants.
        DerivedTemplateFields(**{definition.attribute: self.value})
        _require_text("rule_id", self.rule_id)
        _require_text("extraction_kind", self.extraction_kind)
        _require_text("source_field", self.source_field)
        if self.source_field != "title":
            raise ValueError("source_field must be title")
        _require_text("source_value", self.source_value)


@dataclass(frozen=True, slots=True)
class TemplateContextResolution:
    """Final metadata and context with complete, ordered derived evidence.

    Trace order is producer order and is never sorted. Multiple traces for
    one field are allowed when all match its final value. This wrapper cannot
    verify historical source text; the producer is responsible for capturing
    source_value at extraction time.
    """

    metadata_resolution: MetadataResolution
    context: TemplateContext
    traces: tuple[DerivedFieldTrace, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.metadata_resolution, MetadataResolution):
            raise TypeError("metadata_resolution must be MetadataResolution")
        if not isinstance(self.context, TemplateContext):
            raise TypeError("context must be TemplateContext")
        if self.context.metadata is not self.metadata_resolution.effective_metadata:
            raise ValueError("context.metadata must be the effective_metadata object")
        if not isinstance(self.traces, tuple):
            raise TypeError("traces must be a tuple")
        evidenced_fields: set[str] = set()
        for trace in self.traces:
            if not isinstance(trace, DerivedFieldTrace):
                raise TypeError("traces must contain DerivedFieldTrace objects")
            definition = _DERIVED_DEFINITIONS.get(trace.field_name)
            if definition is None:
                raise ValueError("trace field must be a registered derived field")
            value = getattr(self.context.derived, definition.attribute)
            if value is None or trace.value != value:
                raise ValueError("trace value must match the final derived value")
            evidenced_fields.add(trace.field_name)
        for name, definition in _DERIVED_DEFINITIONS.items():
            if (
                getattr(self.context.derived, definition.attribute) is not None
                and name not in evidenced_fields
            ):
                raise ValueError(f"derived field requires a trace: {name}")


class TemplateContextResolver(Protocol):
    """Resolve normalized metadata into a context with derived provenance."""

    def resolve(self, resolution: MetadataResolution) -> TemplateContextResolution: ...


class IdentityTemplateContextResolver:
    """Preserve normalization unchanged; produce no derived values or traces."""

    def resolve(self, resolution: MetadataResolution) -> TemplateContextResolution:
        if not isinstance(resolution, MetadataResolution):
            raise TypeError("resolution must be MetadataResolution")
        return TemplateContextResolution(
            metadata_resolution=resolution,
            context=TemplateContext(metadata=resolution.effective_metadata),
        )

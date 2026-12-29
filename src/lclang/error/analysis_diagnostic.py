"""Source diagnostics and proposed edits for host applications.

Defines ``AnalysisDiagnostic`` and ``TextEdit``.
"""

from __future__ import annotations

from dataclasses import KW_ONLY, dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from lclang.error.codes.e8_data_model_error_code import DataModelErrorCode
from lclang.error.diagnostic_records import (
    RelatedLocation,
    detach_diagnostic_span,
    validate_diagnostic_text,
    validate_document_id,
    validate_record_tuple,
)
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor

if TYPE_CHECKING:
    import lclang.lang
else:
    # Resolve the public type when inspected, without starting the language engine here.
    import lclang


@guard_constructor(
    LclValidationError, DataModelErrorCode.E31_DIAGNOSTIC_RECORD_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class TextEdit:
    """Propose a replacement without reading or modifying a document.

    :param span: Range to replace, stored without its snapshot.
    :param replacement: New text. Empty text deletes the selected range.
    :param document_id: Optional host document identifier.
    :raises LclValidationError: If any field has an unsupported type.
    """

    span: lclang.lang.SourceSpan
    replacement: str = field(repr=False)
    document_id: int | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        """Validate the edit and detach the original document.

        :raises LclValidationError: If any field has an unsupported type.
        """
        validate_document_id(self.document_id)
        validate_diagnostic_text(self.replacement, allow_empty=True)
        object.__setattr__(self, "span", detach_diagnostic_span(self.span))


@guard_constructor(
    LclValidationError, DataModelErrorCode.E31_DIAGNOSTIC_RECORD_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class AnalysisDiagnostic:
    """Describe a source issue without retaining a source snapshot or runtime values.

    :param code: Nonempty builtin or application-defined identifier.
    :param severity: Unitless editor classification, error, warning or information.
    :param message: Nonempty display text explaining the issue.
    :param span: Primary range, or None for an issue without source coordinates.
    :param document_id: Optional host document identifier.
    :param related_locations: Other ranges that explain the issue.
    :param expected_type: Optional display name of the expected type.
    :param actual_type: Optional display name of the inferred type.
    :param suggestions: Display hints in preferred order.
    :param fixes: Proposed edits that the host can choose to apply.
    :raises LclValidationError: If a field has an invalid type or value.
    """

    code: str
    severity: Literal["error", "warning", "information"]
    message: str
    span: lclang.lang.SourceSpan | None
    _: KW_ONLY
    document_id: int | None = None
    related_locations: tuple[RelatedLocation, ...] = ()
    expected_type: str | None = None
    actual_type: str | None = None
    suggestions: tuple[str, ...] = ()
    fixes: tuple[TextEdit, ...] = ()

    def __post_init__(self) -> None:
        """Validate each field and keep only the primary coordinates.

        :raises LclValidationError: If a field has an invalid type or value.
        """
        validate_document_id(self.document_id)
        if issubclass(type(self.code), StrEnum):
            object.__setattr__(self, "code", str.__str__(self.code))
        validate_diagnostic_text(self.code)
        validate_diagnostic_text(self.message)
        validate_diagnostic_text(self.severity)
        if self.severity not in ("error", "warning", "information"):
            raise LclValidationError(
                "severity must be error, warning or information",
                code=DataModelErrorCode.E31_DIAGNOSTIC_SEVERITY,
            )
        if self.span is not None:
            object.__setattr__(self, "span", detach_diagnostic_span(self.span))
        for name in (self.expected_type, self.actual_type):
            if name is not None:
                validate_diagnostic_text(name)
        validate_record_tuple(
            self.related_locations, RelatedLocation, "related locations", exact=True
        )
        validate_record_tuple(self.suggestions, str, "suggestions", exact=True)
        validate_record_tuple(self.fixes, TextEdit, "fixes", exact=True)

"""Detached immutable records for source, loading and evaluation diagnostics.

Defines ``RelatedLocation``, ``DiagnosticValue``, ``EvaluationContextFrame``,
``ConfigLoadFrame``, ``validate_record_tuple``, ``validate_callable_definition``,
``detach_diagnostic_span``, ``validate_document_id`` and ``validate_diagnostic_text``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from lclang.error.codes.e0_general_error_code import GeneralErrorCode
from lclang.error.codes.e8_data_model_error_code import DataModelErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor

if TYPE_CHECKING:
    import lclang.lang
    import lclang.utils
else:
    # Keep source-free diagnostics usable before either public package loads.
    import lclang


def detach_diagnostic_span(span: lclang.lang.SourceSpan) -> lclang.lang.SourceSpan:
    """Keep the origin and coordinates without retaining the source document.

    :param span: Required range of a location or proposed edit.
    :returns: Equivalent range without a source snapshot.
    :raises LclValidationError: If the range is not a source span.
    """
    from lclang.lang.common.source_location import SourceOrigin, SourcePosition, SourceSpan

    if (
        type(span) is not SourceSpan
        or type(span.origin) is not SourceOrigin
        or type(span.origin.name) is not str
        or (span.origin.path is not None and type(span.origin.path) is not type(Path()))
        or type(span.start) is not SourcePosition
        or type(span.end) is not SourcePosition
    ):
        raise LclValidationError(
            "diagnostic range requires a plain source origin and positions",
            code=GeneralErrorCode.E11_SPAN_TYPE,
        )
    return SourceSpan(span.origin, span.start, span.end)


def validate_document_id(document_id: int | None) -> None:
    """Check the optional host identifier without interpreting its numeric value.

    :param document_id: Identifier of a document instance in this analysis.
    :raises LclValidationError: If a supplied identifier is not an integer.
    """
    if document_id is not None and type(document_id) is not int:
        raise LclValidationError(
            "document ID must be an integer excluding bool, or None",
            code=DataModelErrorCode.E31_DOCUMENT_ID_TYPE,
        )


def validate_diagnostic_text(value: str, *, allow_empty: bool = False) -> None:
    """Check display text without invoking the supplied object's formatter.

    :param value: Diagnostic text supplied by the caller.
    :param allow_empty: Whether an empty string has meaning in this field.
    :raises LclValidationError: If required text is missing or has the wrong type.
    """
    if type(value) is not str:
        raise LclValidationError(
            "diagnostic fields must be text", code=GeneralErrorCode.E11_MESSAGE_TYPE
        )
    if not value and not allow_empty:
        raise LclValidationError(
            "diagnostic text cannot be empty", code=GeneralErrorCode.E11_MESSAGE_EMPTY
        )


@guard_constructor(
    LclValidationError, DataModelErrorCode.E31_DIAGNOSTIC_RECORD_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class RelatedLocation:
    """Identify another range that helps explain a diagnostic.

    :param span: Source range, stored without its snapshot.
    :param message: Nonempty display text explaining this location.
    :param document_id: Optional host document identifier.
    :raises LclValidationError: If a field is invalid.
    """

    span: lclang.lang.SourceSpan
    message: str
    document_id: int | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        """Validate the related location and discard the source snapshot.

        :raises LclValidationError: If a field is invalid.
        """
        validate_document_id(self.document_id)
        validate_diagnostic_text(self.message)
        object.__setattr__(self, "span", detach_diagnostic_span(self.span))


def validate_callable_definition(value: lclang.utils.PythonCallableDefinition | None) -> None:
    """Validate optional detached host implementation metadata.

    :param value: Code metadata supplied to a diagnostic record.
    :raises LclValidationError: If value is not a callable definition or None.
    """
    from lclang.utils.python_callable_definition import PythonCallableDefinition

    if value is not None and not isinstance(value, PythonCallableDefinition):
        raise LclValidationError(
            "callable definition must be PythonCallableDefinition or None",
            code=DataModelErrorCode.E31_CALLABLE_DEFINITION_TYPE,
        )


@guard_constructor(
    LclValidationError, DataModelErrorCode.E31_DIAGNOSTIC_RECORD_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class DiagnosticValue:
    """Describe one value already read during the failed evaluation.

    :param name: Actual runtime or lexical name.
    :param span: Source occurrence that requested the value.
    :param type_name: Concrete type label at failure time.
    :param value: Protected, bounded value representation, never the host object.
    :param masked: Whether the value was redacted before representation.
    :param source: Actual lookup source, or unknown when provenance was unavailable.
    :param callable_definition: Optional detached Python implementation location.
    :raises LclValidationError: If a field has an unsupported type.
    :raises LclValidationError: If the name or type label is empty.
    """

    name: str
    span: lclang.lang.SourceSpan
    type_name: str
    value: str
    masked: bool = False
    source: str = "unknown"
    callable_definition: lclang.utils.PythonCallableDefinition | None = None

    def __post_init__(self) -> None:
        """Validate a detached read snapshot.

        :raises LclValidationError: If a snapshot field has an unsupported type.
        :raises LclValidationError: If the name or type label is empty.
        """
        from lclang.lang.common.source_location import SourceSpan

        validate_callable_definition(self.callable_definition)

        if not all(
            isinstance(item, str) for item in (self.name, self.type_name, self.value, self.source)
        ):
            raise LclValidationError(
                "diagnostic value names, types, and representations must be strings",
                code=DataModelErrorCode.E31_DIAGNOSTIC_VALUE_NAMES_TYPES_AND_REPRESENTATIONS_MUST_BE_STRINGS,
            )
        if not isinstance(self.span, SourceSpan) or not isinstance(self.masked, bool):
            raise LclValidationError(
                "diagnostic value requires a SourceSpan and Boolean mask",
                code=DataModelErrorCode.E31_DIAGNOSTIC_VALUE_REQUIRES_A_SOURCESPAN_AND_BOOLEAN_MASK,
            )
        if not self.name or not self.type_name or not self.source:
            raise LclValidationError(
                "diagnostic value name and type cannot be empty",
                code=DataModelErrorCode.E31_DIAGNOSTIC_VALUE_NAME_AND_TYPE_CANNOT_BE_EMPTY,
            )


@guard_constructor(
    LclValidationError, DataModelErrorCode.E31_DIAGNOSTIC_RECORD_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class EvaluationContextFrame:
    """Describe an active definition, function call, or dynamic file target.

    :param name: Actual qualified owner or lexical function label.
    :param span: Source range of the evaluated expression.
    :param expression: Source-oriented expression fallback for source-less ASTs.
    :param used_values: Immutable protected read snapshots in occurrence order.
    :param kind: Unitless frame category selected by the evaluation boundary.
    :param masked: Whether the owner expression and failure must be redacted.
    :param callable_definition: Optional implementation location for a Python call.
    :raises LclValidationError: If a frame field has an unsupported type.
    :raises LclValidationError: If the name is empty or kind is unsupported.
    """

    name: str
    span: lclang.lang.SourceSpan
    expression: str
    used_values: tuple[DiagnosticValue, ...] = ()
    kind: Literal["definition", "function", "target", "python-call"] = "definition"
    masked: bool = False
    callable_definition: lclang.utils.PythonCallableDefinition | None = None

    def __post_init__(self) -> None:
        """Validate the immutable failure context.

        :raises LclValidationError: If a frame field has an unsupported type.
        :raises LclValidationError: If the name or category is invalid.
        """
        from lclang.lang.common.source_location import SourceSpan

        validate_callable_definition(self.callable_definition)

        if not isinstance(self.name, str) or not isinstance(self.expression, str):
            raise LclValidationError(
                "evaluation context name and expression must be strings",
                code=DataModelErrorCode.E31_DIAGNOSTIC_VALUE_NAMES_TYPES_AND_REPRESENTATIONS_MUST_BE_STRINGS,
            )
        if not isinstance(self.span, SourceSpan) or not isinstance(self.masked, bool):
            raise LclValidationError(
                "evaluation context requires a SourceSpan and Boolean mask",
                code=DataModelErrorCode.E31_EVALUATION_CONTEXT_REQUIRES_A_SOURCESPAN_AND_BOOLEAN_MASK,
            )
        validate_record_tuple(self.used_values, DiagnosticValue, "used values")
        if not self.name or self.kind not in {"definition", "function", "target", "python-call"}:
            raise LclValidationError(
                "evaluation context name or kind is invalid",
                code=DataModelErrorCode.E31_EVALUATION_CONTEXT_NAME_OR_KIND_IS_INVALID,
            )


@guard_constructor(
    LclValidationError, DataModelErrorCode.E31_DIAGNOSTIC_RECORD_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class ConfigLoadFrame:
    """Describe one root load or source-level file introduction.

    :param origin: Importing file's unchanged physical or logical origin.
    :param declaration_span: Introduction declaration, or None for a root load.
    :param target: Requested target text, or None before dynamic target resolution.
    :raises LclValidationError: If any frame field has an unsupported type.
    """

    origin: lclang.lang.SourceOrigin
    declaration_span: lclang.lang.SourceSpan | None = None
    target: str | None = None

    def __post_init__(self) -> None:
        """Validate the detached loading frame.

        :raises LclValidationError: If any frame field has an unsupported type.
        """
        from lclang.lang.common.source_location import SourceOrigin, SourceSpan

        if not isinstance(self.origin, SourceOrigin):
            raise LclValidationError(
                "config load origin must be a SourceOrigin",
                code=DataModelErrorCode.E31_CONFIG_LOAD_ORIGIN_MUST_BE_A_SOURCEORIGIN,
            )
        if self.declaration_span is not None and not isinstance(self.declaration_span, SourceSpan):
            raise LclValidationError(
                "config load declaration span must be a SourceSpan or None",
                code=DataModelErrorCode.E31_CONFIG_LOAD_DECLARATION_SPAN_MUST_BE_A_SOURCESPAN_OR_NONE,
            )
        if self.target is not None and not isinstance(self.target, str):
            raise LclValidationError(
                "config load target must be a string or None",
                code=DataModelErrorCode.E31_DIAGNOSTIC_VALUE_NAMES_TYPES_AND_REPRESENTATIONS_MUST_BE_STRINGS,
            )


def validate_record_tuple(
    value: object, record_type: type[object], label: str, *, exact: bool = False
) -> None:
    """Validate one public immutable diagnostic sequence.

    :param value: Candidate record tuple from an untyped caller.
    :param record_type: Concrete record type accepted by the sequence.
    :param label: Human-readable sequence name for validation failures.
    :param exact: Reject subclasses that can carry additional host state in detached records.
    :raises LclValidationError: If the value is not a tuple of the required records.
    """
    if exact:
        valid = type(value) is tuple and all(
            type(item) is record_type for item in cast(tuple[object, ...], value)
        )
    else:
        valid = isinstance(value, tuple) and all(
            isinstance(item, record_type) for item in cast(tuple[object, ...], value)
        )
    if not valid:
        raise LclValidationError(
            f"{label} must be a tuple of {record_type.__name__} records",
            code=DataModelErrorCode.E31_ARGUMENT_MUST_BE_A_TUPLE_OF_VALUE_RECORDS,
        )

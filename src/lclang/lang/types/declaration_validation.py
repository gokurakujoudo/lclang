"""Validation shared by hand-written host type declarations.

Defines ``require_declaration``, ``is_record_sequence``, ``freeze_sequence``, ``validate_label``,
``validate_unique_names``, ``validate_scalar`` and ``Scalar``.
"""

from collections.abc import Iterable, Sequence
from math import isfinite

from lclang.error import DataModelErrorCode, LclValidationError

type Scalar = str | int | float | bool | None


def require_declaration(
    valid: bool,
    message: str,
    code: DataModelErrorCode = DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR,
) -> None:
    """Report an invalid declaration without interpolating private inputs.

    :param valid: Whether the constraint holds.
    :param message: Description of the failed constraint.
    :param code: Registered identifier for this validation.
    :raises LclValidationError: If the constraint fails.
    """
    if not valid:
        raise LclValidationError(message, code=code)


def is_record_sequence(value: object) -> bool:
    """Check container shape without treating text as a sequence of records.

    :param value: Sequence supplied by the host.
    :returns: Whether the input can hold ordered declaration fields.
    """
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def freeze_sequence[T](items: Sequence[T], item_type: type[T]) -> tuple[T, ...]:
    """Detach a sequence of validated records.

    :param items: Ordered records supplied by the caller.
    :param item_type: Expected concrete record class.
    :returns: Immutable copy with no caller-owned sequence.
    :raises LclValidationError: If the sequence or any item has the wrong type.
    """
    require_declaration(
        is_record_sequence(items),
        "expected a sequence of declaration records",
    )
    result = tuple(items)
    require_declaration(all(type(item) is item_type for item in result), "invalid declaration item")
    return result


def validate_label(name: str, description: str) -> None:
    """Check a declaration name and its optional prose.

    :param name: Simple or qualified identifier.
    :param description: Text displayed by the host.
    :raises LclValidationError: If either field is invalid.
    """
    require_declaration(
        type(name) is str and all(part.isidentifier() for part in name.split(".")),
        "a declaration needs a simple or dotted name",
    )
    require_declaration(type(description) is str, "description must be text")


def validate_unique_names(names: Iterable[str]) -> None:
    """Reject repeated declarations within the same scope.

    :param names: Names in declaration order.
    :raises LclValidationError: If a name occurs more than once.
    """
    values = tuple(names)
    require_declaration(
        len(values) == len(set(values)),
        "duplicate declaration",
        DataModelErrorCode.E81_TYPE_DECLARATION_CONFLICT,
    )


def validate_scalar(value: Scalar) -> None:
    """Restrict public literal metadata to finite JSON primitives.

    :param value: Explicit literal or enum member value.
    :raises LclValidationError: If a runtime object or nonfinite number was supplied.
    """
    require_declaration(
        type(value) in (str, int, bool, type(None)) or type(value) is float and isfinite(value),
        "public literal values must be finite JSON scalars",
    )

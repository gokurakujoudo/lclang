"""Immutable structural types for host bindings.

Defines ``TypeDescriptor`` and ``get_display_name``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING

from lclang.error import DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.types.declaration_validation import (
    Scalar,
    freeze_sequence,
    is_record_sequence,
    require_declaration,
    validate_label,
    validate_scalar,
)

# The package exports the recursive signature once both record classes are defined.
# Keep the qualifier available to get_type_hints without importing a partial facade.
if TYPE_CHECKING:
    import lclang.lang.types
else:
    import lclang

# Unitless kind tags distinguish references into the declaration table from inline shapes.
NAMED_KINDS = ("named", "instance", "class", "enum", "namespace", "generic", "typevar")
INLINE_KINDS = ("unknown", "none", "union", "literal", "callable", "self")


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
@dataclass(frozen=True, slots=True)
class TypeDescriptor:
    """Describe a type without retaining a runtime value.

    :param kind: Shape tag, such as ``named``, ``generic``, ``union`` or ``callable``.
    :param name: Type identifier for a named reference or generic constructor.
    :param args: Type arguments or alternatives in declaration order.
    :param literals: Explicit public alternatives for a literal type.
    :param signatures: Call signatures for a callable, including overloads.
    :param _alias: Display label for a reference where alias expansion stopped.
    :raises LclValidationError: If the fields do not match the shape.
    """

    kind: str
    _: KW_ONLY
    name: str | None = None
    args: Sequence[TypeDescriptor] = ()
    literals: Sequence[Scalar] = ()
    signatures: Sequence[lclang.lang.types.CallableSignature] = ()
    _alias: str | None = field(default=None, repr=False, compare=False)
    # Include scalar kinds in equality because True, 1 and 1.0 compare equal in Python.
    _literal_types: tuple[str, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Validate each shape and detach the caller's sequences."""
        from lclang.lang.types.callable_signature import CallableSignature

        require_declaration(
            type(self.kind) is str and self.kind in NAMED_KINDS + INLINE_KINDS,
            "unknown type descriptor kind",
        )
        require_declaration(
            (self.kind in NAMED_KINDS) == (self.name is not None),
            "type name does not match its kind",
        )
        if self.name is not None:
            validate_label(self.name, "")
        require_declaration(
            self._alias is None or self.kind == "unknown" and type(self._alias) is str,
            "only an unresolved type can carry an alias label",
        )
        args = freeze_sequence(self.args, TypeDescriptor)
        require_declaration(
            bool(args) == (self.kind in ("generic", "union")),
            "type arguments require a union or generic type",
        )
        require_declaration(is_record_sequence(self.literals), "invalid literals")
        literals = tuple(self.literals)
        require_declaration(
            bool(literals) == (self.kind == "literal"), "invalid literal alternatives"
        )
        for value in literals:
            validate_scalar(value)
        signatures = freeze_sequence(
            self.signatures, CallableSignature, DataModelErrorCode.E81_INVALID_SIGNATURE
        )
        require_declaration(
            self.kind != "callable" or bool(signatures),
            "a callable requires at least one signature",
            DataModelErrorCode.E81_INVALID_SIGNATURE,
        )
        require_declaration(
            self.kind == "callable" or not signatures, "only a callable can declare signatures"
        )
        object.__setattr__(self, "args", args)
        object.__setattr__(self, "literals", literals)
        object.__setattr__(self, "_literal_types", tuple(type(v).__name__ for v in literals))
        object.__setattr__(self, "signatures", signatures)


def get_display_name(value: TypeDescriptor) -> str | None:
    """Keep recursive alias labels separate from names used for type lookup.

    :param value: Type being described in a diagnostic.
    :returns: A declared name or an unresolved alias label, if available.
    """
    return value.name or value._alias  # pyright: ignore[reportPrivateUsage]

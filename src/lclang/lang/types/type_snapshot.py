"""Immutable copies of host type catalogs.

Defines ``TypeSnapshot`` and ``freeze_catalog``.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from lclang.error import DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.common.binding_names import validate_real_conflicts
from lclang.lang.types.declaration_validation import require_declaration
from lclang.lang.types.type_declaration import TypeBinding, TypeDeclaration


def freeze_catalog[T: (TypeDeclaration, TypeBinding)](
    entries: Mapping[str, T], item_type: type[T]
) -> Mapping[str, T]:
    """Validate keys and detach a catalog before returning a read-only view.

    :param entries: Caller-owned name table.
    :param item_type: Required immutable record class.
    :returns: Independent name table.
    :raises LclValidationError: If the input or its keys and values are invalid.
    """
    require_declaration(isinstance(entries, Mapping), "expected a mapping of declarations")
    result = dict(entries)
    require_declaration(
        all(type(k) is str and type(v) is item_type and k == v.name for k, v in result.items()),
        "catalog keys must match their declarations",
    )
    return MappingProxyType(result)


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
@dataclass(frozen=True, slots=True)
class TypeSnapshot:
    """Share immutable declarations across analyses.

    :param declarations: Type definitions by stable identifier.
    :param bindings: Visible host names by qualified spelling.
    :raises LclValidationError: If either table is invalid.
    """

    declarations: Mapping[str, TypeDeclaration]
    bindings: Mapping[str, TypeBinding]

    def __post_init__(self) -> None:
        """Copy both mappings before checking for conflicting binding prefixes."""
        object.__setattr__(self, "declarations", freeze_catalog(self.declarations, TypeDeclaration))
        object.__setattr__(self, "bindings", freeze_catalog(self.bindings, TypeBinding))
        validate_real_conflicts(self.bindings)

"""Immutable copies of host type catalogs.

Defines ``TypeSnapshot``, ``freeze_catalog``, ``validate_references`` and ``collect_unavailable``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from lclang.error import (
    AnalysisDiagnostic,
    DataModelErrorCode,
    LanguageErrorCode,
    LclValidationError,
)
from lclang.error.operation_guard import guard_constructor
from lclang.lang.common.binding_names import validate_real_conflicts
from lclang.lang.types.declaration_validation import require_declaration
from lclang.lang.types.type_declaration import TypeBinding, TypeDeclaration, iter_member_types


def validate_references(
    declarations: Mapping[str, TypeDeclaration], bindings: Mapping[str, TypeBinding]
) -> None:
    """Check inline shapes once without expanding recursive declarations.

    :param declarations: Final declarations after applying overrides.
    :param bindings: Final visible bindings, including inherited names.
    :raises LclValidationError: If a named target is missing or incompatible.
    """
    pending = [binding.type for binding in bindings.values()]
    for declaration in declarations.values():
        pending.extend(iter_member_types(declaration))
    seen: set[int] = set()
    while pending:
        item = pending.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if item.kind in ("instance", "class", "enum", "namespace"):
            expected = "class" if item.kind == "instance" else item.kind
            target = declarations.get(str(item.name))
            require_declaration(
                target is not None
                and (target.kind == expected or item.kind == "class" and target.kind == "enum"),
                "type reference requires a matching declaration",
            )
        pending.extend(item.args)
        for signature in item.signatures:
            pending.append(signature.return_type)
            pending.extend(p.type for p in signature.parameters)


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
    :param diagnostics: Warnings computed from visible registrations.
    :param _unavailable: Registration names with unavailable Python annotations.
    :raises LclValidationError: If either table is invalid.
    """

    declarations: Mapping[str, TypeDeclaration]
    bindings: Mapping[str, TypeBinding]
    diagnostics: tuple[AnalysisDiagnostic, ...] = field(init=False)
    _unavailable: frozenset[tuple[str, str | None]] = field(
        default=frozenset[tuple[str, str | None]](), kw_only=True, repr=False
    )

    def __post_init__(self) -> None:
        """Copy both mappings before checking for conflicting binding prefixes."""
        object.__setattr__(self, "declarations", freeze_catalog(self.declarations, TypeDeclaration))
        object.__setattr__(self, "bindings", freeze_catalog(self.bindings, TypeBinding))
        validate_real_conflicts(self.bindings)
        validate_references(self.declarations, self.bindings)
        require_declaration(
            type(self._unavailable) is frozenset
            and all(
                type(item) is tuple
                and len(item) == 2
                and type(item[0]) is str
                and (
                    item[0] in self.bindings
                    if item[1] is None
                    else type(item[1]) is str and item[0] in self.declarations
                )
                for item in self._unavailable
            ),
            "annotation warnings must refer to registered names",
        )
        warnings = tuple(
            AnalysisDiagnostic(
                str(LanguageErrorCode.E55_ANNOTATION_UNAVAILABLE),
                "warning",
                f"Python type information for '{name}' is incomplete.",
                None,
                suggestions=("Supply an explicit type, member or signature.",),
            )
            for name in sorted({name for name, _ in self._unavailable})
            if name not in self.bindings or not self.bindings[name].masked
        )
        object.__setattr__(self, "diagnostics", warnings)


def collect_unavailable(base: TypeSnapshot) -> set[tuple[str, str | None]]:
    """Copy warning sites so a derived environment can override a single member.

    :param base: Original snapshot.
    :returns: Name and member pairs. None identifies a binding and an empty member
        identifies a declaration whose annotations could not be inspected.
    """
    # Only this module carries private registration state across snapshots.
    names = base._unavailable  # pyright: ignore[reportPrivateUsage]
    return set(names)

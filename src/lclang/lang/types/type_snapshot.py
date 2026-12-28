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
from lclang.lang.types.type_declaration import TypeBinding, TypeDeclaration


def validate_references(
    declarations: Mapping[str, TypeDeclaration], bindings: Mapping[str, TypeBinding]
) -> None:
    """Check inline shapes once without expanding recursive declarations.

    :param declarations: Final declarations after applying overrides.
    :param bindings: Final visible bindings, including inherited names.
    :raises LclValidationError: If a named target is missing or incompatible.
    """
    pending = [binding.type for binding in bindings.values()]
    pending.extend(m.type for d in declarations.values() for m in d.members)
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
                target is not None and target.kind == expected,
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
    _unavailable: frozenset[str] = field(default=frozenset[str](), kw_only=True, repr=False)

    def __post_init__(self) -> None:
        """Copy both mappings before checking for conflicting binding prefixes."""
        object.__setattr__(self, "declarations", freeze_catalog(self.declarations, TypeDeclaration))
        object.__setattr__(self, "bindings", freeze_catalog(self.bindings, TypeBinding))
        validate_real_conflicts(self.bindings)
        validate_references(self.declarations, self.bindings)
        require_declaration(
            type(self._unavailable) is frozenset
            and all(
                type(name) is str and (name in self.declarations or name in self.bindings)
                for name in self._unavailable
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
            for name in sorted(self._unavailable)
            if name not in self.bindings or not self.bindings[name].masked
        )
        object.__setattr__(self, "diagnostics", warnings)


def collect_unavailable(
    base: TypeSnapshot,
    declarations: Mapping[str, TypeDeclaration],
    bindings: Mapping[str, TypeBinding],
    gaps: set[str],
) -> frozenset[str]:
    """Retain warnings only for inherited names that are still in effect.

    :param base: Original snapshot.
    :param declarations: Locally declared type definitions.
    :param bindings: Locally declared bindings.
    :param gaps: Names that lack type information after registration.
    :returns: Current unresolved names, detached from the builder.
    """
    # Only this module carries private registration state across snapshots.
    names = base._unavailable  # pyright: ignore[reportPrivateUsage]
    return names.difference(declarations, bindings).union(gaps)

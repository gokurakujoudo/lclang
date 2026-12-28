"""Freeze editor evidence without retaining a solver, runtime values or a mutable schema.

Defines ``Range``, ``get_range``, ``FieldHint``, ``BoundCall``, ``QueryIndex``
and ``freeze_query_index``.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from lclang.lang.analysis.analysis_document import TypedExpression
from lclang.lang.analysis.call_results import CallResolution
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.types import CallableSignature, TypeDeclaration, TypeDescriptor
from lclang.lang.types.declaration_validation import Scalar

type Range = tuple[int, int]


def get_range(span: SourceSpan) -> Range:
    """Read a local half-open range without retaining the source snapshot.

    :param span: Original source interval.
    :returns: Start and end code-point offsets.
    """
    return span.start.offset, span.end.offset


@dataclass(frozen=True, slots=True)
class FieldHint:
    """Keep a registered field's public hints in the language layer.

    :param pattern: Dotted name with optional single-segment wildcards.
    :param type: Expected type for the whole field.
    :param description: Public field documentation.
    :param allowed_values: Explicit scalar completion candidates.
    :param default_display: Optional display text, never inserted as an expression.
    """

    pattern: str
    type: TypeDescriptor
    description: str = ""
    allowed_values: tuple[Scalar, ...] = ()
    default_display: str | None = None


@dataclass(frozen=True, slots=True)
class BoundCall:
    """Keep only the signature evidence needed after analysis.

    :param signatures: Specialized overloads in declaration order.
    :param matches: Best matching overload indices, empty after a failed binding.
    :param arguments: Source argument index and bound parameter name pairs.
    """

    signatures: tuple[CallableSignature, ...]
    matches: tuple[int, ...]
    arguments: tuple[tuple[int, str], ...]


@dataclass(frozen=True, slots=True)
class QueryIndex:
    """Retain the semantic evidence for one expanded document instance.

    :param document_id: Analysis-local document number.
    :param bindings: Effective paths in the document's visible namespace.
    :param locals: Lexical declarations and their visible offset intervals.
    :param types: Inferred types at exact expression ranges.
    :param expected: Parameter and field expectations by expression range.
    :param calls: Resolved calls keyed by their original source intervals.
    :param declarations: Nominal types used to resolve members.
    :param fields: Public field suggestions prepared by a configuration adapter.
    :param alias: Complete imported path prefix, empty at the root.
    """

    document_id: int
    bindings: Mapping[str, Symbol]
    locals: tuple[tuple[Symbol, tuple[Range, ...]], ...]
    types: Mapping[Range, TypeDescriptor]
    expected: Mapping[Range, TypeDescriptor]
    calls: Mapping[Range, BoundCall]
    declarations: Mapping[str, TypeDeclaration]
    fields: tuple[FieldHint, ...]
    alias: str

    def get_visible(self, offset: int) -> tuple[Symbol, ...]:
        """Overlay enclosing locals in declaration order on the visible roots.

        :param offset: Original cursor offset.
        :returns: One symbol per spelling, with inner declarations taking precedence.
        """
        visible = {name: symbol for name, symbol in self.bindings.items() if "." not in name}
        for symbol, ranges in self.locals:
            if any(start <= offset <= end for start, end in ranges):
                visible[symbol.name] = symbol
        return tuple(visible.values())


def freeze_query_index(
    scope: SymbolIndex,
    symbols: Sequence[Symbol],
    declarations: Mapping[str, TypeDeclaration],
    expressions: Mapping[int, TypedExpression],
    expected_types: Mapping[int, TypeDescriptor],
    calls: Mapping[int, CallResolution],
    *,
    document_id: int = 0,
    fields: tuple[FieldHint, ...] = (),
    alias: str = "",
    bindings: Mapping[str, Symbol] | None = None,
) -> QueryIndex:
    """Detach one document's evidence from its mutable inference tables.

    :param scope: Indexed visibility ranges and selected global names.
    :param symbols: Final declarations indexed by symbol ID.
    :param declarations: Host and standard class metadata.
    :param expressions: Typed expressions keyed by syntax identity.
    :param expected_types: Required types keyed by the same identities.
    :param calls: Resolved call shapes indexed by call node identity.
    :param document_id: Selected expansion, independent of the physical origin.
    :param fields: Prepared immutable field hints.
    :param alias: Fully qualified prefix for imported field names.
    :param bindings: Optional effective names as written inside this document.
    :returns: Read-only lookup tables containing no AST nodes or mutable analysis state.
    """
    selected = scope.bindings if bindings is None else bindings
    names = {
        name: symbols[symbol.symbol_id]
        for name, symbol in selected.items()
        if symbol.qualified_name not in scope.masked_names
    }
    local = tuple(
        (symbols[key], tuple(map(get_range, ranges)))
        for key, ranges in scope.visibility.items()
        if symbols[key].document_id == document_id
    )
    types: dict[Range, TypeDescriptor] = {}
    expected: dict[Range, TypeDescriptor] = {}
    resolved: dict[Range, BoundCall] = {}
    for key, expression in expressions.items():
        if expression.document_id != document_id:
            continue
        location = get_range(expression.span)
        types[location] = expression.type
        if key in expected_types:
            expected[location] = expected_types[key]
        if key in calls:
            value = calls[key]
            resolved[location] = BoundCall(
                value.signatures,
                value.matched_indices,
                tuple((arg.argument_index, arg.parameter.name) for arg in value.arguments),
            )
    return QueryIndex(
        document_id,
        MappingProxyType(names),
        local,
        MappingProxyType(types),
        MappingProxyType(expected),
        MappingProxyType(resolved),
        MappingProxyType(dict(declarations)),
        fields,
        alias,
    )

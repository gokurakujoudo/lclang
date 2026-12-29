"""Freeze editor evidence without retaining a solver, runtime values or a mutable schema.

Defines ``Range``, ``Slot``, ``get_range``, ``FieldHint``, ``BoundCall``, ``QueryIndex``,
``collect_spreads``, ``find_masked_expressions``, ``QuerySettings`` and ``QueryBuilder``.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import chain
from types import MappingProxyType

from lclang.lang.analysis.argument_binding import CallInputs, expand_keywords, expand_positional
from lclang.lang.analysis.assignability import get_literal_value
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.record_fields import RecordFields
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.analysis.type_compatibility import UNKNOWN
from lclang.lang.ast import LclAstNode, LclCall, LclDict, LclList, LclTuple
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.types import CallableSignature, TypeDeclaration, TypeDescriptor
from lclang.lang.types.declaration_validation import Scalar

type Range = tuple[int, int]
type Slot = tuple[Range, str | None]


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
    :param paths: Local spellings of resolved receiver symbols by expression range.
    :param spreads: Expanded arguments of incomplete calls keyed by their operand ranges.
    :param literals: Parsed scalar arguments that distinguish incomplete overloads.
    :param locals: Lexical declarations and their visible offset intervals.
    :param types: Inferred types at exact expression ranges.
    :param records: Visible record fields by expression range.
    :param expected: Parameter and field expectations by expression range.
    :param calls: Resolved calls keyed by their original source intervals.
    :param declarations: Nominal types used to resolve members.
    :param fields: Public field suggestions prepared by a configuration adapter.
    :param alias: Complete imported path prefix, empty at the root.
    """

    document_id: int
    bindings: Mapping[str, Symbol]
    paths: Mapping[Range, str]
    spreads: Mapping[Range, tuple[Slot, ...]]
    literals: Mapping[Range, Scalar]
    locals: tuple[tuple[Symbol, tuple[Range, ...]], ...]
    types: Mapping[Range, TypeDescriptor]
    records: Mapping[Range, RecordFields]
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


def find_masked_expressions(scope: SymbolIndex) -> set[int]:
    """Suppress editor metadata for private bindings and expressions derived from them.

    :param scope: Lexical bindings with globally unique symbol identities.
    :returns: Syntax identities to omit when freezing types and call evidence.
    """
    private = {
        symbol.symbol_id
        for symbol in scope.bindings.values()
        if symbol.qualified_name in scope.masked_names
    }
    masked: set[int] = set()
    if private:
        for root in scope.roots:
            for node in reversed(tuple(root.walk())):
                symbol = scope.resolve_node(node)
                if (symbol and symbol.symbol_id in private) or any(
                    id(child) in masked for child in node.children()
                ):
                    masked.add(id(node))
    return masked


def collect_spreads(
    roots: Sequence[LclAstNode],
    types: Mapping[Range, TypeDescriptor],
    literals: dict[Range, Scalar],
) -> dict[Range, tuple[Slot, ...]]:
    """Keep literals and expand star arguments for calls and recovered fragments.

    :param roots: Semantic fragments belonging to this physical document.
    :param types: Public expression types, excluding masked operands.
    :param literals: Destination for direct and unpacked scalar arguments.
    :returns: Exact supplied slots for each statically expandable argument.
    """

    def read(node: LclAstNode) -> TypeDescriptor:
        """Read a type without revisiting the expression.

        :param node: Supplied argument or nested display item.
        :returns: Static evidence for the item.
        """
        location = get_range(node.span)
        value = get_literal_value(node)
        if location in types and (value is None or isinstance(value, (str, int, float))):
            literals[location] = value
        return types.get(location, UNKNOWN)

    result: dict[Range, tuple[Slot, ...]] = {}
    arguments = (
        argument.value
        for root in roots
        for call in root.walk()
        if isinstance(call, LclCall)
        for argument in call.arguments
    )
    for node in chain(roots, arguments):
        location = get_range(node.span)
        snapshot = node.span.snapshot
        if snapshot is None or location not in types:
            continue
        operand_type = read(node)
        end = location[0]
        while end and snapshot.text[end - 1].isspace():
            end -= 1
        if not end or snapshot.text[end - 1] != "*":
            continue
        inputs = CallInputs()
        if isinstance(node, LclDict) and snapshot.text[end - 2 : end] == "**":
            expand_keywords(inputs, 0, node, read)
            result[location] = tuple(
                (get_range(arg.node.span), arg.name) for arg in inputs.keywords
            )
        elif isinstance(node, (LclList, LclTuple)) or operand_type.name == "tuple":
            expand_positional(inputs, 0, node, read)
            result[location] = tuple(
                (get_range(arg.node.span), None) if arg else (location, "*")
                for arg in inputs.positional
            )
    return result


@dataclass(frozen=True, slots=True)
class QuerySettings:
    """Supply only choices specific to one document expansion.

    :param symbols: Declarations adjusted for pending overrides, if needed.
    :param bindings: Local spellings and qualified bindings visible in this document.
    :param fields: Schema hints for configuration completions.
    :param alias: Complete imported path prefix.
    """

    symbols: Sequence[Symbol] | None = None
    bindings: Mapping[str, Symbol] | None = None
    fields: tuple[FieldHint, ...] = ()
    alias: str = ""


class QueryBuilder:
    """Group evidence once and discard the solver after freezing every document."""

    def __init__(self, state: InferenceState) -> None:
        """Partition expressions and roots by expansion before building indexes.

        :param state: Completed inference shared across all document instances.
        """
        self.state = state
        self.declarations = MappingProxyType(dict(state.declarations))
        masked = find_masked_expressions(state.scope)
        self.private_arguments = {
            id(arg.value)
            for key, call in state.calls.items()
            if key in masked
            for arg in call.arguments
        }
        self.by_document: dict[int, list[int]] = {}
        for key, expression in state.expressions.items():
            if key not in masked:
                self.by_document.setdefault(expression.document_id, []).append(key)
        self.roots: dict[int, list[LclAstNode]] = {}
        for root in state.scope.roots:
            if (item := state.expressions.get(id(root))) is not None:
                self.roots.setdefault(item.document_id, []).append(root)

    def freeze_document(self, document_id: int, settings: QuerySettings) -> QueryIndex:
        """Detach one document's evidence from the mutable inference tables.

        :param document_id: Expansion identity, independent of the physical source.
        :param settings: Optional overrides for this expansion.
        :returns: Read-only lookup tables without syntax nodes or solver state.
        """
        state = self.state
        scope = state.scope
        symbols = state.symbols if settings.symbols is None else settings.symbols
        selected = scope.bindings if settings.bindings is None else settings.bindings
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
        shapes: dict[Range, RecordFields] = {}
        paths: dict[Range, str] = {}
        visible = {symbol.symbol_id: name for name, symbol in names.items()}
        expected: dict[Range, TypeDescriptor] = {}
        resolved: dict[Range, BoundCall] = {}
        for key in self.by_document.get(document_id, ()):
            expression = state.expressions[key]
            location = get_range(expression.span)
            symbol = scope.node_symbols.get(key)
            if symbol and symbol.symbol_id in visible:
                paths[location] = visible[symbol.symbol_id]
            types[location] = expression.type
            if key in state.records.expressions:
                shapes[location] = state.records.expressions[key]
            if key in state.expected_types and key not in self.private_arguments:
                expected[location] = state.expected_types[key]
            if key in state.calls:
                value = state.calls[key]
                resolved[location] = BoundCall(
                    value.signatures,
                    value.matched_indices,
                    tuple((arg.argument_index, arg.parameter.name) for arg in value.arguments),
                )
        literals: dict[Range, Scalar] = {}
        return QueryIndex(
            document_id,
            MappingProxyType(names),
            MappingProxyType(paths),
            MappingProxyType(collect_spreads(self.roots.get(document_id, ()), types, literals)),
            MappingProxyType(literals),
            local,
            MappingProxyType(types),
            MappingProxyType(shapes),
            MappingProxyType(expected),
            MappingProxyType(resolved),
            self.declarations,
            settings.fields,
            settings.alias,
        )

"""Track field identities for record expressions and their aliases.

Defines ``RecordFields``, ``combine_fields`` and ``RecordEvidence``.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from types import MappingProxyType

from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.symbols import Symbol
from lclang.lang.analysis.type_compatibility import NONE
from lclang.lang.ast import LclAstNode, LclRecordDisplay
from lclang.lang.common.source_location import SourceSpan, advance_source_position
from lclang.lang.types import TypeDescriptor

type RecordFields = Mapping[str, tuple[Symbol, ...]]


def combine_fields(alternatives: Iterable[RecordFields | None]) -> RecordFields | None:
    """Keep names present on every record and all distinct sources of each field.

    :param alternatives: Possible field tables, with None for an unknown shape.
    :returns: Shared fields, or None if a source lacks field evidence.
    """
    choices = iter(alternatives)
    fields = next(choices, None)
    if fields is None:
        return None
    for other in choices:
        if other is None:
            return None
        if fields is not other:
            fields = MappingProxyType(
                {
                    name: tuple({s.symbol_id: s for s in (*items, *other[name])}.values())
                    for name, items in fields.items()
                    if name in other
                }
            )
    return fields


class RecordEvidence:
    """Track field tables separately from the host's nominal type catalog."""

    def __init__(self) -> None:
        """Index expressions by node identity and declarations by symbol ID."""
        self.expressions: dict[int, RecordFields] = {}
        self.bindings: dict[int, RecordFields] = {}

    def define_fields(
        self,
        node: LclRecordDisplay,
        document_id: int,
        read: Callable[[LclAstNode], TypeDescriptor],
        symbols: list[Symbol],
    ) -> None:
        """Give each field its own name range within this expansion of the record.

        :param node: Record whose values have already been inferred.
        :param document_id: Document instance containing the display.
        :param read: Inferred type of each field value.
        :param symbols: Destination for navigable field declarations.
        """
        fields: dict[str, tuple[Symbol, ...]] = {}
        for field in node.fields:
            origin = field.span
            end = advance_source_position(origin.start, field.name)
            span = detach_diagnostic_span(SourceSpan(origin.origin, origin.start, end))
            symbol = Symbol(
                len(symbols),
                field.name,
                f"LclRecord.{field.name}",
                "record_field",
                read(field.value),
                document_id,
                span,
            )
            symbols.append(symbol)
            self.bind(symbol, field.value)
            fields[field.name] = (symbol,)
        self.expressions[id(node)] = MappingProxyType(fields)

    def bind(self, symbol: Symbol, value: LclAstNode) -> None:
        """Share the immutable field table with a declaration.

        :param symbol: Binding or field receiving the value.
        :param value: Expression that supplies this value.
        """
        if (fields := self.expressions.get(id(value))) is not None:
            self.bindings[symbol.symbol_id] = fields

    def follow(self, node: LclAstNode, symbols: Sequence[Symbol]) -> None:
        """Carry nested fields through an alias or a member access.

        :param node: Reference or access expression.
        :param symbols: Possible definitions of the referenced value.
        """
        fields = combine_fields(self.bindings.get(symbol.symbol_id) for symbol in symbols)
        if fields is not None:
            self.expressions[id(node)] = fields

    def combine(
        self,
        node: LclAstNode,
        values: Iterable[LclAstNode],
        read: Callable[[LclAstNode], TypeDescriptor],
    ) -> None:
        """Propagate only fields common to all non-null alternatives.

        :param node: Expression selecting one of the supplied values.
        :param values: Branches that can provide a result.
        :param read: Inferred type used to distinguish null from unknown.
        """
        fields = combine_fields(
            self.expressions.get(id(value)) for value in values if read(value) != NONE
        )
        if fields is not None:
            self.expressions[id(node)] = fields

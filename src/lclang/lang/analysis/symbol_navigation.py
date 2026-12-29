"""Document-local position lookup and analysis-wide symbol navigation.

Defines ``SymbolNavigation`` and ``build_navigation``.
"""

from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from lclang.lang.analysis.symbols import Reference, Symbol


@dataclass(frozen=True, slots=True)
class SymbolNavigation:
    """Index declaration and reference tokens belonging to one analysis result.

    :param symbols: Global symbol identities, including external declarations.
    :param positions: Disjoint occurrence ranges, sorted by document and start offset.
        Each entry holds a document identity, start, exclusive end and symbol identity.
    :param uses: Reference tuples by identity, excluding declaration sites.

    Callers validate positions against the selected document's source index.
    Equal paths and offsets in two imports still identify separate occurrences.
    """

    symbols: Mapping[int, Symbol]
    positions: tuple[tuple[int, int, int, int], ...]
    uses: Mapping[int, tuple[Reference, ...]]

    def find_symbol_at(self, offset: int, *, document_id: int = 0) -> Symbol | None:
        """Locate the bound identity at a declaration or reference token.

        :param offset: Validated code-point offset in the selected revision.
        :param document_id: Source instance in this result.
        :returns: Matched symbol, or None outside a resolved token.
        """
        index = bisect_right(self.positions, (document_id, offset), key=lambda entry: entry[:2])
        if not index:
            return None
        owner, _, end, identity = self.positions[index - 1]
        if owner != document_id or offset >= end:
            return None
        return self.symbols[identity]

    def find_definition_at(self, offset: int, *, document_id: int = 0) -> Symbol | None:
        """Find the declaration selected by lexical or member resolution.

        :param offset: Validated code-point offset in the selected revision.
        :param document_id: Source instance containing the occurrence.
        :returns: The declaration, or None for unresolved names and implicit path prefixes.

        Host declarations retain their names and types even when the host
        supplies no source location.
        """
        symbol = self.find_symbol_at(offset, document_id=document_id)
        if symbol is None or symbol.document_id is None:
            return symbol
        return symbol if symbol.span is not None else None

    def find_references_of(self, offset: int, *, document_id: int = 0) -> tuple[Reference, ...]:
        """Find all uses of the exact symbol selected at the cursor.

        :param offset: Validated code-point offset in the selected revision.
        :param document_id: Source instance containing the occurrence.
        :returns: Uses in document and source order, including the selected use.
        """
        symbol = self.find_symbol_at(offset, document_id=document_id)
        return () if symbol is None else self.uses.get(symbol.symbol_id, ())


def build_navigation(
    symbols: tuple[Symbol, ...], references: tuple[Reference, ...]
) -> SymbolNavigation:
    """Build a reusable lookup from already resolved analysis evidence.

    :param symbols: All declarations with analysis-wide identities.
    :param references: Uses resolved to those identities across all source instances.
    :returns: Read-only index detached from construction state.

    A catalog declaration can supply a jump destination without being a
    token in any analyzed document. A binding without a source range can
    still have uses. Unresolved spellings have no shared identity.
    """
    by_id = {symbol.symbol_id: symbol for symbol in symbols}
    positions = [
        (symbol.document_id, symbol.span.start.offset, symbol.span.end.offset, symbol.symbol_id)
        for symbol in symbols
        if symbol.document_id is not None and symbol.span is not None
    ]
    uses: dict[int, list[Reference]] = {}
    for reference in sorted(
        references, key=lambda item: (item.document_id, item.span.start.offset)
    ):
        identity = reference.symbol_id
        if identity is None:
            continue
        positions.append(
            (
                reference.document_id,
                reference.span.start.offset,
                reference.span.end.offset,
                identity,
            )
        )
        uses.setdefault(identity, []).append(reference)
    return SymbolNavigation(
        MappingProxyType(by_id),
        tuple(sorted(positions)),
        MappingProxyType({identity: tuple(items) for identity, items in uses.items()}),
    )

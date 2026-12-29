"""Index the innermost expression at each change of source range.

Defines ``TypeRanges``, ``Candidate`` and ``index_expression_ranges``.
"""

from collections.abc import Mapping
from heapq import heappop, heappush
from types import MappingProxyType

from lclang.lang.analysis.analysis_document import TypedExpression
from lclang.lang.types import TypeDescriptor

type Candidate = tuple[int, int, TypedExpression]
type TypeRanges = Mapping[int, tuple[tuple[int, TypeDescriptor | None], ...]]


def index_expression_ranges(expressions: tuple[TypedExpression, ...]) -> TypeRanges:
    """Select the shortest active span at each start and exclusive end.

    :param expressions: Typed ranges in result order, which breaks ties.
    :returns: Sorted change points per document. A null value starts a gap.
    """
    events: dict[int, dict[int, list[Candidate]]] = {}
    for order, item in enumerate(expressions):
        start, end = item.span.start.offset, item.span.end.offset
        positions = events.setdefault(item.document_id, {})
        positions.setdefault(start, []).append((end - start, order, item))
        positions.setdefault(end, [])
    result: dict[int, tuple[tuple[int, TypeDescriptor | None], ...]] = {}
    for owner, positions in events.items():
        active: list[Candidate] = []
        ranges: list[tuple[int, TypeDescriptor | None]] = []
        for offset in sorted(positions):
            for candidate in positions[offset]:
                heappush(active, candidate)
            # An enclosing span may become the winner again after a child ends.
            while active and active[0][2].span.end.offset <= offset:
                heappop(active)
            ranges.append((offset, active[0][2].type if active else None))
        result[owner] = tuple(ranges)
    return MappingProxyType(result)

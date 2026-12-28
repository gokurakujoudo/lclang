"""Immutable editor syntax independent of the executable AST.

Defines ``SyntaxNode``, ``project_expression`` and ``find_incomplete_nodes``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from lclang.error import GeneralErrorCode, LanguageErrorCode, LclValidationError
from lclang.error.diagnostic_records import validate_record_tuple
from lclang.error.operation_guard import guard_constructor
from lclang.lang.ast import LclAstNode
from lclang.lang.common.source_location import SourceSpan

# These unitless syntax categories belong to larger forms. Only their
# expression children can serve as independent roots in semantic analysis.
_PARTS = frozenset(
    (
        "parameter",
        "comprehension_clause",
        "formatted_value",
        "string_text",
        "with_item",
        "except_handler",
        "key_value",
        "record_field",
        "dict_unpack",
        "slice",
        "starred",
        "positional_argument",
        "star_argument",
        "keyword_argument",
        "keyword_unpack_argument",
    )
)


@guard_constructor(LclValidationError, LanguageErrorCode.E21_EXPRESSION_PARSING_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class SyntaxNode:
    """Describe a complete expression, a missing part or a rejected source range.

    :param kind: Syntactic category in lower snake case.
    :param span: Original source range, possibly empty for missing input.
    :param children: Direct syntax children in source order.
    :param expected: Possible continuations at an incomplete node.
    :raises LclValidationError: If the node or its child tuples are malformed.
    """

    kind: str
    span: SourceSpan
    children: tuple[SyntaxNode, ...] = ()
    expected: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Verify the immutable shape of this node.

        :raises LclValidationError: If the node fields are invalid.
        """
        if type(self.kind) is not str or not self.kind:
            raise LclValidationError(
                "syntax kind must be nonempty text", code=GeneralErrorCode.E11_MESSAGE_TYPE
            )
        if not isinstance(self.span, SourceSpan):
            raise LclValidationError(
                "syntax requires a SourceSpan", code=GeneralErrorCode.E11_SPAN_TYPE
            )
        validate_record_tuple(self.children, SyntaxNode, "syntax children", exact=True)
        validate_record_tuple(self.expected, str, "expected syntax", exact=True)


def project_expression(
    root: LclAstNode, repairs: dict[int, SyntaxNode]
) -> tuple[SyntaxNode, tuple[LclAstNode, ...]]:
    """Project a strict parse into syntax and isolate its untouched subtrees.

    :param root: Temporary AST from original or repaired tokens.
    :param repairs: Markers keyed by the identity of a virtual token's end position.
    :returns: Editor syntax and maximal complete subexpressions without invented nodes.

    Each repair gets a distinct position object even at the same offset.
    Postorder traversal assigns it to the innermost node ending there.
    Grouping may replace that end position, so a marker without a matching
    identity belongs to the innermost enclosing range instead.
    """
    syntax: dict[int, SyntaxNode] = {}
    fragments: dict[int, tuple[LclAstNode, ...]] = {}
    incomplete: set[int] = set()
    nodes = list(root.walk())
    nodes.reverse()
    owners: dict[int, list[SyntaxNode]] = {}
    for point, marker in repairs.items():
        owner = next((node for node in nodes if id(node.span.end) == point), None)
        if owner is None:
            offset = marker.span.start.offset
            owner = next(
                (
                    node
                    for node in nodes
                    if node.span.start.offset <= offset <= node.span.end.offset
                ),
                root,
            )
        owners.setdefault(id(owner), []).append(marker)
    for node in nodes:
        kind = re.sub(r"(?<!^)(?=[A-Z])", "_", type(node).__name__[3:]).lower()
        children = node.children()
        parts = tuple(syntax[id(child)] for child in children)
        markers = owners.get(id(node), ())
        expected: tuple[str, ...] = ()
        span = node.span
        for marker in markers:
            expected = marker.expected
            if marker.kind == "missing_delimiter":
                parts += (marker,)
                if kind == "call":
                    kind = "incomplete_call"
            else:
                kind = marker.kind
                if kind == "missing_expression":
                    span = marker.span
        syntax[id(node)] = SyntaxNode(kind, span, parts, expected)
        if markers or any(id(child) in incomplete for child in children):
            incomplete.add(id(node))
        if id(node) in incomplete or kind in _PARTS:
            fragments[id(node)] = tuple(item for child in children for item in fragments[id(child)])
        else:
            fragments[id(node)] = (node,)
    return syntax[id(root)], fragments[id(root)]


def find_incomplete_nodes(document: SyntaxNode) -> tuple[SyntaxNode, ...]:
    """Collect unfinished structures and rejected ranges without recursive descent.

    :param document: Editor tree for one document.
    :returns: Incomplete nodes in preorder.
    """
    stack = [document]
    result: list[SyntaxNode] = []
    while stack:
        node = stack.pop()
        if node.expected or node.kind in ("invalid_token", "error_expression"):
            result.append(node)
        stack.extend(reversed(node.children))
    return tuple(result)

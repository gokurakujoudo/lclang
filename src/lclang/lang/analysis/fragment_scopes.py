"""Preserve arrow parameter scopes around independently recovered expressions.

Defines ``visit_fragments`` and ``bind_parameters``.
"""

from collections.abc import Mapping, Sequence

from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.query_index import Range, get_range
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import Symbol
from lclang.lang.ast import LclAstNode
from lclang.lang.engine.parser.syntax_node import SyntaxNode
from lclang.lang.engine.parser.tolerant_parse_result import TolerantParseResult


def bind_parameters(
    resolver: ScopeResolver,
    function: SyntaxNode,
    outer: Mapping[str, Symbol],
    text: str,
) -> dict[str, Symbol]:
    """Bind the real names in an unfinished arrow without creating a runtime AST.

    :param resolver: Lexical symbol builder for this document instance.
    :param function: Incomplete function containing editor parameter nodes.
    :param outer: Enclosing bindings, also used by the defaults.
    :param text: Original document text.
    :returns: Nested scope that applies only to the body.
    """
    inner = dict(outer)
    body = detach_diagnostic_span(function.children[-1].span)
    for parameter in function.children[:-1]:
        # Later identifiers belong to the default expression.
        for name in resolver.get_name_spans(*get_range(parameter.span))[:1]:
            spelling = text[name.start.offset : name.end.offset]
            symbol = resolver.add_symbol(spelling, "parameter", name)
            resolver.visibility[symbol.symbol_id] = (body,)
            inner[spelling] = symbol
    return inner


def visit_fragments(
    resolver: ScopeResolver, syntax: TolerantParseResult, roots: Sequence[LclAstNode]
) -> None:
    """Associate recovered roots with enclosing scopes before normal name resolution.

    :param resolver: Lexical resolver with global bindings already selected.
    :param syntax: Editor syntax retaining unfinished arrows and their parameter ranges.
    :param roots: All semantic roots of this document, in source order.
    """
    scopes: dict[Range, Mapping[str, Symbol]] = {}
    if syntax.incomplete_nodes:
        locations = {get_range(node.span) for node in roots}
        pending: list[tuple[SyntaxNode, Mapping[str, Symbol]]] = [(syntax.document, {})]
        while pending:
            node, scope = pending.pop()
            location = get_range(node.span)
            if location in locations:
                scopes[location] = scope
            elif node.kind == "function" and node.children:
                inner = bind_parameters(resolver, node, scope, syntax.source.text)
                pending.append((node.children[-1], inner))
                pending.extend((child, scope) for child in reversed(node.children[:-1]))
            else:
                pending.extend((child, scope) for child in reversed(node.children))
    for root in roots:
        resolver.visit(root, scopes.get(get_range(root.span), {}))

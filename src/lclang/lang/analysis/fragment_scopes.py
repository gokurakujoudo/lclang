"""Bind arrow parameters and iteration targets around recovered expressions.

Defines ``PendingScope``, ``visit_fragments``, ``bind_parameters``, ``bind_clauses``,
``bind_aliases`` and ``infer_fragments``.
"""

from collections.abc import Mapping, Sequence

from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.container_inference import infer_item
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.query_index import Range, get_range
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import Symbol
from lclang.lang.analysis.type_inference import infer_expression
from lclang.lang.ast import LclAstNode
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.parser.syntax_node import SyntaxNode
from lclang.lang.engine.parser.tolerant_parse_result import TolerantParseResult

type PendingScope = tuple[SyntaxNode, Mapping[str, Symbol]]


def bind_parameters(
    resolver: ScopeResolver,
    children: Sequence[SyntaxNode],
    outer: Mapping[str, Symbol],
    text: str,
) -> dict[str, Symbol]:
    """Bind the real names in an unfinished arrow without creating a runtime AST.

    :param resolver: Lexical symbol builder for this document instance.
    :param children: Parameters and body, excluding any missing grouping delimiter.
    :param outer: Enclosing bindings, also used by the defaults.
    :param text: Original document text.
    :returns: Nested scope that applies only to the body.
    """
    inner = dict(outer)
    body = detach_diagnostic_span(children[-1].span)
    for parameter in children[:-1]:
        # Later identifiers belong to the default expression.
        for name in resolver.get_name_spans(*get_range(parameter.span))[:1]:
            spelling = text[name.start.offset : name.end.offset]
            symbol = resolver.add_symbol(spelling, "parameter", name)
            resolver.tables.visibility[symbol.symbol_id] = (body,)
            inner[spelling] = symbol
    return inner


def bind_clauses(
    resolver: ScopeResolver,
    node: SyntaxNode,
    outer: Mapping[str, Symbol],
    roots: Mapping[Range, LclAstNode],
    iterations: dict[int, Symbol],
    text: str,
) -> list[PendingScope]:
    """Visit each iterable before introducing its target to filters and later clauses.

    :param resolver: Lexical symbol builder for this document.
    :param node: Unfinished comprehension or generator.
    :param outer: Enclosing bindings, visible in the first iterable.
    :param roots: Complete expression fragments at their physical ranges.
    :param iterations: Destination for complete iterables and their target symbols.
    :param text: Original document text.
    :returns: Child scopes in binding order, with the result expression last.
    """
    pending: list[PendingScope] = []
    head = node.children[0]
    scope = dict(outer)
    clauses = [item for item in node.children[1:] if item.kind == "comprehension_clause"]
    for clause in clauses:
        target, iterable, *filters = clause.children
        pending.append((iterable, scope))
        start, end = get_range(target.span)
        name = text[start:end]
        tail = SourceSpan(node.span.origin, iterable.span.end, clauses[-1].span.end)
        symbol = resolver.bind_local(
            roots[start, end], name, "comprehension", target.span, head.span, tail
        )
        scope = {**scope, name: symbol}
        if source := roots.get(get_range(iterable.span)):
            iterations[id(source)] = symbol
        pending.extend((child, scope) for child in filters)
    pending.append((head, scope))
    return pending


def bind_aliases(
    resolver: ScopeResolver, node: SyntaxNode, outer: Mapping[str, Symbol], text: str
) -> list[PendingScope]:
    """Bind each real alias only after its context expression or exception type.

    :param resolver: Lexical symbol builder for this document.
    :param node: Partial with expression or exception handler.
    :param outer: Bindings visible before the first alias.
    :param text: Original document text.
    :returns: Initializers and body with their respective scopes.
    """
    pending: list[PendingScope] = []
    parts = [part for part in node.children if part.kind != "missing_delimiter"]
    body = parts[-1]
    scope = dict(outer)
    for part in parts[:-1]:
        pending.append((part, scope))
        if node.kind == "with":
            kind = "with"
            start = part.children[0].span.end
            end = part.span.end
        else:
            kind = "except"
            start = part.span.end
            end = body.span.start
        for span in resolver.get_name_spans(start.offset, end.offset)[:1]:
            name = text[span.start.offset : span.end.offset]
            alias = resolver.add_symbol(name, kind, span)
            resolver.tables.visibility[alias.symbol_id] = (
                SourceSpan(node.span.origin, end, body.span.end),
            )
            scope = {**scope, name: alias}
    pending.append((body, scope))
    return pending


def visit_fragments(
    resolver: ScopeResolver,
    syntax: TolerantParseResult,
    roots: Sequence[LclAstNode],
    *,
    outer: Mapping[str, Symbol] | None = None,
) -> dict[int, Symbol]:
    """Associate recovered roots with enclosing scopes before normal name resolution.

    :param resolver: Lexical resolver with global bindings already selected.
    :param syntax: Editor syntax retaining the partial enclosing expressions.
    :param roots: All semantic roots of this document, in source order.
    :param outer: Optional local aliases for an imported document.
    :returns: Iteration targets keyed by the identity of a complete iterable.
    """
    scopes: dict[Range, Mapping[str, Symbol]] = {}
    iterations: dict[int, Symbol] = {}
    initial = outer or {}
    if syntax.incomplete_nodes:
        locations = {get_range(node.span): node for node in roots}
        pending: list[PendingScope] = [(syntax.document, initial)]
        while pending:
            node, scope = pending.pop()
            location = get_range(node.span)
            if location in locations:
                scopes[location] = scope
            elif node.kind == "function" and node.children:
                parts = [c for c in node.children if c.kind != "missing_delimiter"]
                inner = bind_parameters(resolver, parts, scope, syntax.source.text)
                pending.append((parts[-1], inner))
                pending.extend((child, scope) for child in reversed(parts[:-1]))
            elif node.kind in ("with", "except_handler"):
                pending.extend(reversed(bind_aliases(resolver, node, scope, syntax.source.text)))
            elif node.kind in (
                "list_comprehension",
                "set_comprehension",
                "dict_comprehension",
                "generator",
            ):
                nested = bind_clauses(
                    resolver, node, scope, locations, iterations, syntax.source.text
                )
                pending.extend(reversed(nested))
            else:
                pending.extend((child, scope) for child in reversed(node.children))
    for root in roots:
        if id(root) not in resolver.tables.node_symbols:
            resolver.visit(root, scopes.get(get_range(root.span), initial))
    return iterations


def infer_fragments(
    state: InferenceState,
    roots: Sequence[LclAstNode],
    iterations: Mapping[int, Symbol],
) -> None:
    """Infer complete iterables before target references in a partial expression.

    :param state: Semantic evidence shared by the fragments.
    :param roots: Parsed roots of this expression or configuration field.
    :param iterations: Loop bindings from the lexical pass, indexed by iterable identity.
    """
    inputs = [root for root in roots if id(root) in iterations]
    for source in sorted(inputs, key=lambda root: iterations[id(root)].symbol_id):
        value = infer_expression(state, source)
        state.set_binding(iterations[id(source)], infer_item(value))
    for root in roots:
        if id(root) not in iterations:
            infer_expression(state, root)

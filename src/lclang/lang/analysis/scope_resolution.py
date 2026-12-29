"""Bind expression uses to lexical declarations.

Defines ``ScopeResolver`` and ``index_expression``.
"""

from collections.abc import Mapping

from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.symbol_table import SymbolTable, is_environment
from lclang.lang.analysis.symbols import Reference, Symbol, SymbolIndex
from lclang.lang.ast import (
    LclAstNode,
    LclAttribute,
    LclConstant,
    LclDictComprehension,
    LclExceptHandler,
    LclFunction,
    LclGenerator,
    LclListComprehension,
    LclName,
    LclSafeAttribute,
    LclSetComprehension,
    LclSubscript,
    LclWith,
)
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.lexer.source_tokens import SourceTokens
from lclang.lang.types import TypeSnapshot


class ScopeResolver(SymbolTable):
    """Associate binding sites and uses with a symbol without reading runtime values."""

    def bind_local(
        self,
        node: LclAstNode,
        name: str,
        kind: str,
        span: SourceSpan,
        *ranges: SourceSpan,
    ) -> Symbol:
        """Remember the declaration node and where its name enters scope.

        :param node: Parameter, loop target, context item or exception handler.
        :param name: Identifier introduced by the node.
        :param kind: Role of this declaration.
        :param span: Exact spelling of the identifier.
        :param ranges: Physical regions in which the binding is visible.
        :returns: A fresh identity for the nested scope.
        """
        symbol = self.add_symbol(name, kind, span)
        self.node_symbols[id(node)] = symbol
        self.visibility[symbol.symbol_id] = tuple(detach_diagnostic_span(s) for s in ranges)
        return symbol

    def record_reference(
        self, node: LclAstNode, span: SourceSpan, name: str, kind: str, symbol: Symbol | None
    ) -> None:
        """Attach a use and its optional declaration to a specific node.

        :param node: Syntax node that performs the lookup.
        :param span: Name token or literal proxy subscript.
        :param name: Complete path, name or member segment.
        :param kind: Lookup category, independent of its success.
        :param symbol: Declaration visible here, if one exists.
        """
        self.node_references[id(node)] = Reference(
            self.document.document_id,
            detach_diagnostic_span(span),
            name,
            kind,
            None if symbol is None else symbol.symbol_id,
        )
        if symbol is not None:
            self.node_symbols[id(node)] = symbol

    def visit_access(
        self, node: LclAttribute | LclSafeAttribute | LclSubscript, scope: Mapping[str, Symbol]
    ) -> None:
        """Resolve a flat binding only through a known scoped receiver.

        :param node: Normal attribute, safe attribute or subscription.
        :param scope: Lexically enclosing bindings.
        """
        self.visit(node.value, scope)
        receiver = self.node_symbols.get(id(node.value))
        if isinstance(node, LclSubscript):
            self.visit(node.index, scope)
            if (
                receiver is None
                or receiver.kind != "proxy"
                or not isinstance(node.index, LclConstant)
                or type(node.index.value) is not str
                or node.index.value.startswith("_")
            ):
                return
            segment = node.index.value
            span = node.index.span
        else:
            segment = str(node.name)
            span = self.get_name_spans(node.value.span.end.offset, node.span.end.offset)[0]
            if receiver is None or (
                receiver.kind != "proxy"
                and not (
                    is_environment(receiver)
                    and segment not in {"get", "field_names"}
                    and f"env.{segment}" in self.bindings
                )
            ):
                self.record_reference(node, span, segment, "member", None)
                return
        path = f"{receiver.qualified_name}.{segment}"
        self.record_reference(node, span, path, "path", self.bindings.get(path))

    def visit(self, node: LclAstNode, scope: Mapping[str, Symbol]) -> None:
        """Visit a parsed expression in the scope used by the interpreter.

        :param node: Current syntax node.
        :param scope: Nearest visible declaration for each local spelling.
        """
        if isinstance(node, LclName):
            name = node.identifier
            span = self.get_name_spans(node.span.start.offset, node.span.end.offset)[0]
            self.record_reference(
                node, span, name, "name", scope.get(name) or self.bindings.get(name)
            )
        elif isinstance(node, (LclAttribute, LclSafeAttribute, LclSubscript)):
            self.visit_access(node, scope)
        elif isinstance(node, LclFunction):
            inner = dict(scope)
            for parameter in node.parameters:
                if parameter.default is not None:
                    self.visit(parameter.default, scope)
                span = self.get_name_spans(parameter.span.start.offset, parameter.span.end.offset)[
                    0
                ]
                inner[parameter.name] = self.bind_local(
                    parameter, parameter.name, "parameter", span, node.body.span
                )
            self.visit(node.body, inner)
        elif isinstance(node, LclWith):
            inner = dict(scope)
            for item in node.items:
                self.visit(item.context, inner)
                if item.target is not None:
                    span = self.get_name_spans(item.context.span.end.offset, item.span.end.offset)[
                        0
                    ]
                    active = SourceSpan(node.span.origin, item.span.end, node.body.span.end)
                    inner[item.target] = self.bind_local(item, item.target, "with", span, active)
            self.visit(node.body, inner)
        elif isinstance(node, LclExceptHandler):
            inner = dict(scope)
            if node.exception is not None:
                self.visit(node.exception, scope)
                if node.name is not None:
                    span = self.get_name_spans(
                        node.exception.span.end.offset, node.body.span.start.offset
                    )[0]
                    inner[node.name] = self.bind_local(
                        node, node.name, "except", span, node.body.span
                    )
            self.visit(node.body, inner)
        elif isinstance(
            node, (LclListComprehension, LclSetComprehension, LclDictComprehension, LclGenerator)
        ):
            inner = dict(scope)
            head = node.entry if isinstance(node, LclDictComprehension) else node.element
            for clause in node.clauses:
                self.visit(clause.iterable, inner)
                target = clause.target
                tail = SourceSpan(
                    node.span.origin, clause.iterable.span.end, node.clauses[-1].span.end
                )
                inner[target.identifier] = self.bind_local(
                    target, target.identifier, "comprehension", target.span, head.span, tail
                )
                for condition in clause.conditions:
                    self.visit(condition, inner)
            self.visit(head, inner)
        else:
            for child in node.children():
                self.visit(child, scope)


def index_expression(
    node: LclAstNode,
    *,
    source: SourceTokens,
    document_id: int = 0,
    environment: TypeSnapshot | None = None,
    standard_types: TypeSnapshot | None = None,
    parent_id: int | None = None,
    introduction_span: SourceSpan | None = None,
) -> SymbolIndex:
    """Index one parsed expression against explicit catalogs.

    :param node: Root of the expression parsed from the source.
    :param source: Tokens for the complete physical input and revision.
    :param document_id: Local instance number assigned by the caller.
    :param environment: Host declarations without their values.
    :param standard_types: Optional catalog of standard declarations.
    :param parent_id: Document that introduced this source, if any.
    :param introduction_span: Introducing directive in the parent.
    :returns: A read-only lexical index, including unresolved uses.
    """
    resolver = ScopeResolver(
        source, document_id, environment, standard_types, parent_id, introduction_span
    )
    resolver.select_bindings({})
    resolver.visit(node, {})
    return resolver.freeze((node,))

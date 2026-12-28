"""Infer configuration types in dependency order and check effective fields.

Defines ``get_active_expressions``, ``find_dependency``, ``order_definitions``,
``infer_definitions`` and ``infer_definition``.
"""

from collections.abc import Iterator, Mapping
from contextlib import suppress
from graphlib import CycleError, TopologicalSorter

from lclang.config.analysis.config_schema import ConfigSchema
from lclang.config.analysis.declaration_index import DeclarationIndex, DefinitionSite
from lclang.config.analysis.field_checking import check_field
from lclang.config.analysis.import_resolution import ImportResolution
from lclang.lang.analysis.function_inference import prepare_functions
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.symbol_table import is_environment
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.analysis.type_compatibility import UNKNOWN
from lclang.lang.analysis.type_inference import infer_expression, visit_order
from lclang.lang.ast import (
    LclAstNode,
    LclAttribute,
    LclCall,
    LclConstant,
    LclKeywordArgument,
    LclPositionalArgument,
    LclSafeAttribute,
)
from lclang.lang.common.binding_declaration import get_override_marker, is_frame_proxy


def get_active_expressions(index: DeclarationIndex) -> dict[int, LclAstNode]:
    """Select local expressions that supply a visible binding.

    :param index: Declaration history with host fallback and overrides applied.
    :returns: Expression keyed by each effective declaration's symbol identity.
    """
    return {
        site.symbol.symbol_id: site.expression
        for name, site in index.effective.items()
        if index.scope.bindings[name] is site.symbol
    }


def find_dependency(scope: SymbolIndex, node: LclAstNode) -> Symbol | None:
    """Identify lexical references and literal lookups of scoped environment names.

    :param scope: Binding choices shared by all configuration expressions.
    :param node: One expression in the dependency walk.
    :returns: The referenced symbol, if this expression names a dependency.
    """
    if isinstance(node, LclCall) and isinstance(node.function, (LclAttribute, LclSafeAttribute)):
        member = node.function
        receiver = scope.resolve_node(member.value)
        if member.name == "get" and receiver is not None and is_environment(receiver):
            for arg in node.arguments:
                if isinstance(arg, LclPositionalArgument) or (
                    isinstance(arg, LclKeywordArgument) and arg.name == "name"
                ):
                    if isinstance(arg.value, LclConstant) and type(arg.value.value) is str:
                        return scope.bindings.get(f"env.{arg.value.value}")
                    break
    return scope.resolve_node(node)


def order_definitions(
    index: DeclarationIndex,
    expressions: Mapping[int, LclAstNode],
) -> Iterator[DefinitionSite]:
    """Schedule dependencies first and keep unresolved cycles in source order.

    :param index: Configuration declarations with lexical reference targets.
    :param expressions: Effective definitions keyed by symbol identity.
    :returns: Each source declaration once, including replaced definitions.
    """
    pending = {site.symbol.symbol_id: site for site in index.declarations}
    graph: TopologicalSorter[int] = TopologicalSorter()
    for identity, site in pending.items():
        dependencies = {
            symbol.symbol_id
            for node in visit_order(site.expression)
            if (symbol := find_dependency(index.scope, node)) is not None
            and symbol.symbol_id in expressions
        }
        graph.add(identity, *dependencies)
    # Independent components remain ready. Recursive functions may be legal.
    with suppress(CycleError):
        graph.prepare()
    while graph.is_active():
        ready = graph.get_ready()
        for identity in ready:
            yield pending.pop(identity)
        graph.done(*ready)
    yield from pending.values()


def infer_definition(state: InferenceState, site: DefinitionSite) -> None:
    """Infer one declaration or preserve an unresolved declaration marker.

    :param state: Evidence shared by all roots in the document.
    :param site: Definition in dependency order.
    """
    node = site.expression
    name = site.symbol.qualified_name
    state.masked = name in state.scope.masked_names
    if get_override_marker(node) is not None or is_frame_proxy(node):
        target = state.scope.bindings[name]
        value = target.type if target.document_id is None else UNKNOWN
        state.record(node, value)
    else:
        value = infer_expression(state, node)
    state.set_binding(site.symbol, value)


def infer_definitions(
    index: DeclarationIndex,
    state: InferenceState,
    schema: ConfigSchema | None,
    imports: tuple[ImportResolution, ...],
) -> None:
    """Share one inference pass across all declarations and check only final values.

    :param index: Definitions and expression roots in a single document.
    :param state: Mutable evidence owned by this analysis.
    :param schema: Optional host rules for final field paths.
    :param imports: Directive outcomes, including unavailable input sources.
    """
    aliases = {entry.alias for entry in imports if entry.status == "unresolved"}
    if aliases:
        for identity, reference in state.references.items():
            if reference.symbol_id is not None or reference.kind == "member":
                continue
            parts = reference.name.split(".")
            if None in aliases or any(
                ".".join(parts[:end]) in aliases for end in range(1, len(parts))
            ):
                state.deferred_accesses.add(identity)
    expressions = get_active_expressions(index)
    ordered = tuple(order_definitions(index, expressions))
    # Seed the solver with dependencies first. A long forward chain should
    # not spend its change budget rediscovering each nested return type.
    roots = [site.expression for site in ordered]
    seen = set(map(id, roots))
    roots.extend(node for node in index.scope.roots if id(node) not in seen)
    owners = {id(site.expression): site.symbol.document_id or 0 for site in ordered}
    prepare_functions(state, roots, expressions, find_dependency, root_documents=owners)
    for site in ordered:
        infer_definition(state, site)
    state.masked = False
    if schema is not None:
        for path, site in index.effective.items():
            field = schema.get_field(path)
            if field is not None:
                check_field(state, site, field)

"""Resolve physical declarations and references across independent file expansions.

Defines ``create_resolvers``, ``index_expansion``, ``add_namespace``,
``collect_roots`` and ``defer_accesses``.
"""

from dataclasses import replace
from types import MappingProxyType

from lclang.config.analysis.declaration_index import (
    DeclarationIndex,
    DefinitionSite,
    add_definition,
)
from lclang.config.analysis.expanded_declarations import (
    ExpandedBinding,
    Expansion,
    iter_bindings,
    join_path,
)
from lclang.config.analysis.import_graph import ImportGraph
from lclang.config.analysis.namespace_checking import check_namespaces
from lclang.config.config_document import ConfigDefinition, ConfigImport
from lclang.lang.analysis.fragment_scopes import visit_fragments
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import Symbol
from lclang.lang.ast import LclAstNode
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.parser.tolerant_parse_result import get_source_tokens
from lclang.lang.types import TypeSnapshot


def create_resolvers(
    graph: ImportGraph, environment: TypeSnapshot | None, standard_types: TypeSnapshot | None
) -> list[ScopeResolver]:
    """Share symbol identities across documents without sharing their token ranges.

    :param graph: All materialized document instances.
    :param environment: Optional host declarations.
    :param standard_types: Optional standard declarations.
    :returns: Resolver for each physical source, in document order.
    """
    root = ScopeResolver(
        get_source_tokens(graph.documents[0].syntax), 0, environment, standard_types, None, None
    )
    resolvers = [root]
    for document in graph.documents[1:]:
        resolver = ScopeResolver(
            get_source_tokens(document.syntax),
            document.document_id,
            None,
            None,
            document.parent_id,
            document.introduction_span,
        )
        resolver.symbols = root.symbols
        resolver.masked_names = root.masked_names
        resolver.node_symbols = root.node_symbols
        resolver.node_references = root.node_references
        resolver.visibility = root.visibility
        resolver.bindings = root.bindings
        resolvers.append(resolver)
    return resolvers


def add_namespace(resolver: ScopeResolver, declaration: ConfigImport, name: str) -> Symbol:
    """Register the physical alias span for a resolved or unknown namespace.

    :param resolver: Resolver for the introducing file.
    :param declaration: Named import with a known alias.
    :param name: Full path in the expanded configuration.
    :returns: Named namespace, even when the source has no definitions.
    """
    location = declaration.span
    segments = resolver.get_name_spans(location.start.offset, location.end.offset)
    first = segments[-1 - declaration.alias.count(".")]
    span = SourceSpan(location.origin, first.start, segments[-1].end)
    return resolver.add_symbol(name, "proxy", span)


def collect_roots(
    bindings: tuple[ExpandedBinding, ...], scopes: list[Expansion], resolver: ScopeResolver
) -> list[dict[str, Symbol]]:
    """Restrict alias qualification to roots declared in the same import occurrence.

    :param bindings: All local names and introductions in expansion order.
    :param scopes: Owner and enclosing namespace of each document.
    :param resolver: Global bindings after final overrides.
    :returns: Local names that point to qualified symbols for each import.
    """
    aliases: list[dict[str, Symbol]] = [{} for _ in scopes]
    for item in bindings:
        owner = item.expansion
        if owner.scope_id:
            name = item.local_name.partition(".")[0]
            aliases[owner.scope_id][name] = resolver.bindings[join_path(owner.prefix, name)]
    for scope in scopes[1:]:
        if scope.document.alias:
            parent = scopes[scope.document.parent_id or 0]
            aliases[scope.scope_id] = aliases[parent.scope_id] | aliases[scope.scope_id]
    return aliases


def index_expansion(
    graph: ImportGraph,
    scopes: list[Expansion],
    environment: TypeSnapshot | None,
    standard_types: TypeSnapshot | None,
) -> DeclarationIndex:
    """Index ordered definitions before binding any name uses in their physical files.

    :param graph: Directive outcomes and syntax snapshots.
    :param scopes: Namespace ownership by document ID.
    :param environment: Host types visible to each independent file.
    :param standard_types: Optional standard scope.
    :returns: Shared identities, complete declaration history and final winners.
    """
    resolvers = create_resolvers(graph, environment, standard_types)
    root = resolvers[0]
    sites: list[DefinitionSite] = []
    effective: dict[str, DefinitionSite] = {}
    bindings: dict[str, Symbol] = {}
    aliases: dict[str, Symbol] = {}
    expressions: list[tuple[int, LclAstNode]] = []
    entries = tuple(iter_bindings(graph, scopes))
    history: list[Symbol] = []
    for entry in entries:
        owner = entry.expansion.document.document_id
        resolver = resolvers[owner]
        declaration = entry.declaration
        name = entry.qualified_name
        if isinstance(declaration, ConfigImport):
            aliases[name] = add_namespace(resolver, declaration, name)
            history.append(aliases[name])
        elif isinstance(declaration, ConfigDefinition):
            site = add_definition(resolver, declaration, name)
            sites.append(site)
            effective[name] = site
            bindings[name] = site.symbol
            expressions.append((owner, site.expression))
        else:
            span = declaration.span
            segments = resolver.get_name_spans(span.start.offset, span.end.offset)
            end = segments[entry.local_name.count(".")].end
            location = SourceSpan(span.origin, segments[0].start, end)
            bindings[name] = resolver.add_symbol(name, "incomplete", location, declaration.masked)
            effective.pop(name, None)
            expressions.extend((owner, node) for node in declaration.fragments)
        if not isinstance(declaration, ConfigImport):
            history.append(bindings[name])
    for name, alias in aliases.items():
        bindings.setdefault(name, alias)
    root.select_bindings(bindings)
    check_namespaces(root, scopes, entries, history, graph)
    locals_by_scope = collect_roots(entries, scopes, root)
    groups: list[list[LclAstNode]] = [[] for _ in scopes]
    for owner, node in expressions:
        groups[owner].append(node)
    iterations: dict[int, Symbol] = {}
    aliases_by_document = tuple(MappingProxyType(locals_by_scope[s.scope_id]) for s in scopes)
    for owner, roots in enumerate(groups):
        iterations.update(
            visit_fragments(
                resolvers[owner],
                graph.documents[owner].syntax,
                roots,
                outer=aliases_by_document[owner],
            )
        )
    index = root.freeze(tuple(node for _, node in expressions))
    return DeclarationIndex(
        index,
        tuple(sites),
        MappingProxyType(effective),
        MappingProxyType(iterations),
        aliases_by_document,
    )


def defer_accesses(state: InferenceState, graph: ImportGraph, scopes: list[Expansion]) -> None:
    """Defer names that a pending introduction can supply, replace or shadow.

    :param state: References and inference evidence for this analysis.
    :param graph: Pending and resolved introductions.
    :param scopes: Namespace paths and enclosing lexical scopes.
    """
    open_scopes: dict[int, str] = {}
    # Lexicographic positions put a child between its parent's surrounding
    # declarations. Only the last pending introduction per prefix can win.
    positions: dict[int, tuple[int, ...]] = {0: ()}
    pending: dict[str, tuple[int, ...]] = {}
    for (owner, _), item in graph.edges.items():
        position = (*positions[owner], item.site.offset)
        if item.document_id is not None:
            positions[item.document_id] = position
        if item.status != "unresolved":
            continue
        scope = scopes[owner]
        if not item.alias:
            open_scopes[scope.scope_id] = scope.prefix
        path = join_path(scope.prefix, item.alias) if item.alias else scope.prefix
        pending[path] = position
    if not pending:
        return
    for scope in scopes[1:]:
        parent = scopes[scope.document.parent_id or 0]
        if parent.scope_id in open_scopes:
            open_scopes.setdefault(scope.scope_id, open_scopes[parent.scope_id])
    for identity, reference in state.references.items():
        if reference.kind == "member" or reference.symbol_id in state.scope.visibility:
            continue
        local = open_scopes.get(scopes[reference.document_id].scope_id)
        name = reference.name
        declared: tuple[int, ...] = ()
        if reference.symbol_id is not None:
            symbol = state.symbols[reference.symbol_id]
            name = symbol.qualified_name
            if symbol.document_id is not None and symbol.span is not None:
                declared = (*positions[symbol.document_id], symbol.span.start.offset)
        # An inner using can hide a fallback even if the outer definition
        # follows the import. A declaration in the same scope wins by order.
        parts = name.split(".")
        if (local and not name.startswith(f"{local}.")) or any(
            pending.get(".".join(parts[:end]), ()) > declared for end in range(len(parts))
        ):
            state.deferred_accesses.add(identity)

            state.references[identity] = replace(reference, symbol_id=None)
    # Function inference follows lexical aliases, even before a call has a
    # type. Those aliases and editor queries must see the same unresolved use.
    state.scope = replace(
        state.scope,
        node_symbols=MappingProxyType(
            {
                key: symbol
                for key, symbol in state.scope.node_symbols.items()
                if key not in state.deferred_accesses
            }
        ),
        node_references=MappingProxyType(state.references.copy()),
        references=tuple(
            sorted(
                state.references.values(),
                key=lambda item: (item.document_id, item.span.start.offset),
            )
        ),
    )

"""Resolve file path references before applying each directive.

Defines ``TargetScope``, ``iter_target_scopes``, ``index_targets`` and
``resolve_target_members``.
"""

from collections.abc import Iterator
from copy import copy
from dataclasses import replace

from lclang.config.analysis.expanded_declarations import (
    DirectiveSite,
    ExpandedBinding,
    Expansion,
    join_path,
)
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.analysis.type_inference import infer_expression
from lclang.lang.ast import LclJoinedString, LclName


class TargetScope:
    """Track the declarations available to paths in one independent expansion."""

    def __init__(self, prefix: str, external: dict[str, Symbol]) -> None:
        """Start each named import with only external names.

        :param prefix: Qualified namespace of the enclosing import, empty at the root.
        :param external: Host and standard declarations before configuration overrides.
        """
        self.prefix = prefix
        self.bindings = external.copy()
        self.declared: dict[str, int] = {}
        self.pending: dict[str, int] = {}

    def add_binding(self, symbol: Symbol, order: int, root: ScopeResolver) -> None:
        """Expose a declaration under its local spelling and its qualified path.

        :param symbol: Original declaration identity for this occurrence.
        :param order: Zero for external names, otherwise the one-based expansion position.
        :param root: Global table that owns the implicit namespace symbols.
        """
        path = symbol.qualified_name
        self.declared[path] = order
        local = path.removeprefix(self.prefix + ".")
        parts = local.split(".")
        for length in range(1, len(parts)):
            name = join_path(self.prefix, ".".join(parts[:length]))
            if name not in self.bindings:
                proxy = root.bindings[name]
                # A later explicit alias cannot serve as an earlier implicit prefix.
                if proxy.span is not None:
                    proxy = root.add_symbol(name, "proxy", None)
                self.bindings[name] = proxy
        self.bindings[path] = symbol
        self.bindings[parts[0]] = self.bindings[join_path(self.prefix, parts[0])]

    def visit(self, resolver: ScopeResolver, expression: LclJoinedString) -> None:
        """Bind the target in its lexical scope before any child names become visible.

        :param resolver: Path resolver for this physical source.
        :param expression: Complete path expression with original coordinates.
        """
        resolver.bindings = self.bindings
        resolver.visit(expression, {})
        for node in expression.walk():
            identity = id(node)
            symbol = resolver.node_symbols.get(identity)
            if symbol is None or symbol.symbol_id in resolver.visibility:
                continue
            name = symbol.qualified_name
            parts = name.split(".")
            order = self.declared.get(name, 0)
            # The child can change names below its alias, never the alias itself.
            if any(self.pending.get(".".join(parts[:end]), 0) > order for end in range(len(parts))):
                del resolver.node_symbols[identity]
                reference = resolver.node_references[identity]
                resolver.node_references[identity] = replace(reference, symbol_id=None)


def iter_target_scopes(
    owner: Expansion, scopes: list[Expansion], active: dict[int, TargetScope]
) -> Iterator[TargetScope]:
    """Propagate contributions to parents without exposing parent bindings to children.

    :param owner: Physical occurrence contributing a declaration or unresolved file.
    :param scopes: Parent links and the nearest named import for every occurrence.
    :param active: Only scopes containing a dynamic target need binding tables.
    :returns: Affected target scopes from the nearest named import outwards.
    """
    current = owner.scope_id
    while True:
        if current in active:
            yield active[current]
        if not current:
            break
        current = scopes[scopes[current].document.parent_id or 0].scope_id


def index_targets(
    sequence: tuple[ExpandedBinding | DirectiveSite, ...],
    history: list[Symbol],
    scopes: list[Expansion],
    resolvers: list[ScopeResolver],
    external: dict[str, Symbol],
) -> SymbolIndex | None:
    """Visit complete interpolations in one pass through the expansion history.

    :param sequence: Directives immediately before their aliases and child bindings.
    :param history: Symbol identities in binding order, including overridden values.
    :param scopes: Lexical scope of each source occurrence.
    :param resolvers: Source coordinates and shared declaration identities.
    :param external: Names visible before any configuration definitions.
    :returns: Independent references, or None when no target contains a name.
    """
    targets = {
        id(item): item.declaration.target
        for item in sequence
        if isinstance(item, DirectiveSite)
        and isinstance(item.declaration.target, LclJoinedString)
        and any(isinstance(node, LclName) for node in item.declaration.target.walk())
    }
    if not targets:
        return None
    owners = {item.expansion.scope_id for item in sequence if id(item) in targets}
    root = resolvers[0]
    # Build implicit prefixes from host names alone. Reuse a shared implicit
    # symbol where possible, keeping later explicit aliases out of this snapshot.
    initial = TargetScope("", external)
    for symbol in external.values():
        initial.add_binding(symbol, 0, root)
    active = {key: TargetScope(scopes[key].prefix, initial.bindings) for key in owners}
    # Keep the symbol IDs and source coordinates, but isolate path references
    # from the final-value pass that defers names affected by later directives.
    paths = copy(root)
    paths.bindings = initial.bindings
    paths.node_symbols = {}
    paths.node_references = {}
    symbols = iter(history)
    unresolved: set[int] = set()
    for order, item in enumerate(sequence, 1):
        owner = item.expansion
        if isinstance(item, DirectiveSite):
            if expression := targets.get(id(item)):
                local = copy(resolvers[owner.document.document_id])
                local.node_symbols = paths.node_symbols
                local.node_references = paths.node_references
                active[owner.scope_id].visit(local, expression)
            if item.edge.status == "unresolved":
                unresolved.add(id(item.declaration))
                path = join_path(owner.prefix, item.edge.alias) if item.edge.alias else owner.prefix
                for scope in iter_target_scopes(owner, scopes, active):
                    scope.pending["" if path == scope.prefix else path] = order
        else:
            symbol = next(symbols)
            if id(item.declaration) in unresolved:
                continue
            for scope in iter_target_scopes(owner, scopes, active):
                scope.add_binding(symbol, order, root)
    return paths.freeze(tuple(targets.values()))


def resolve_target_members(state: InferenceState, targets: SymbolIndex) -> None:
    """Share host member identities without treating loader inputs as ordinary values.

    :param state: Configuration analysis before inferring the final field types.
    :param targets: Path references already resolved in source order.
    """
    paths = InferenceState(targets, state.declarations, state.options)
    for expression in targets.roots:
        infer_expression(paths, expression)
    state.symbols = paths.symbols
    state.member_ids = paths.member_ids
    state.references.update(paths.references)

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
from lclang.config.config_document import ConfigDefinition
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.member_resolution import resolve_member
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import UNKNOWN, Symbol, SymbolIndex
from lclang.lang.analysis.type_inference import infer_expression
from lclang.lang.ast import LclJoinedString, LclName
from lclang.lang.runtime.dependency.qualified_dependency import attribute_path
from lclang.lang.types import TypeDeclaration, TypeDescriptor


class TargetScope:
    """Track the declarations available to paths in one independent expansion."""

    def __init__(
        self, prefix: str, external: dict[str, Symbol], declarations: dict[str, TypeDeclaration]
    ) -> None:
        """Start each named import with only external names.

        :param prefix: Qualified namespace of the enclosing import, empty at the root.
        :param external: Host and standard declarations before configuration overrides.
        :param declarations: Type catalog shared by all path scopes.
        """
        self.prefix = prefix
        self.external = external
        self.declarations = declarations
        self.aliases: dict[int, tuple[str, ...]] = {}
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
        local = path.removeprefix(self.prefix + ".")
        if symbol.kind == "runtime":
            symbol = self.external.get(local, symbol)
        self.declared[symbol.qualified_name] = order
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

    def record_alias(self, item: ExpandedBinding, symbol: Symbol, root: ScopeResolver) -> None:
        """Keep a simple name or attribute path for lazy lookup at the directive.

        :param item: Source of this binding in its declaring namespace.
        :param symbol: Physical declaration identity.
        :param root: Lexical index for qualification across completed named imports.
        """
        if not isinstance(item.declaration, ConfigDefinition):
            return
        expression = item.declaration.expression
        parts: tuple[str, ...]
        if isinstance(expression, LclName):
            first, parts = expression, (str(expression.identifier),)
        elif path := attribute_path(expression):
            first, parts = path
        else:
            return
        # Only a completed imported subtree qualifies its local names. Reuse
        # the lexical spelling, never the value selected at the end of the file.
        source = root.node_symbols.get(id(first))
        if item.expansion.prefix != self.prefix and source is not None:
            namespace = source.qualified_name.rpartition(".")[0]
            if not self.prefix or namespace.startswith(f"{self.prefix}."):
                parts = (source.qualified_name, *parts[1:])
        self.aliases[symbol.symbol_id] = parts

    def can_replace(self, symbol: Symbol) -> bool:
        """Check whether a preceding unresolved file may change this path.

        :param symbol: Declaration visible before the directive.
        :returns: Whether the path must remain unbound.
        """
        name = symbol.qualified_name
        parts = name.split(".")
        order = self.declared.get(name, 0)
        # The child can change names below its alias, never the alias itself.
        return any(self.pending.get(".".join(parts[:end]), 0) > order for end in range(len(parts)))

    def infer_alias(self, symbol: Symbol) -> TypeDescriptor:
        """Follow alias chains at the current position without evaluating their values.

        :param symbol: Name used by the target.
        :returns: Declared receiver type, or unknown for cycles and uncertain inputs.
        """
        seen: set[int] = set()
        members: list[str] = []
        while symbol.symbol_id in self.aliases:
            if symbol.symbol_id in seen:
                return UNKNOWN
            seen.add(symbol.symbol_id)
            name, *tail = self.aliases[symbol.symbol_id]
            current = self.bindings.get(name)
            members.extend(reversed(tail))
            while current and current.kind == "proxy" and members:
                current = self.bindings.get(join_path(current.qualified_name, members.pop()))
            if current is None or self.can_replace(current):
                return UNKNOWN
            symbol = current
        value = symbol.type
        for member in reversed(members):
            value = resolve_member(value, member, self.declarations)[0] or UNKNOWN
        return value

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
            if self.can_replace(symbol):
                del resolver.node_symbols[identity]
                reference = resolver.node_references[identity]
                resolver.node_references[identity] = replace(reference, symbol_id=None)
            elif symbol.symbol_id in self.aliases:
                resolver.node_symbols[identity] = replace(symbol, type=self.infer_alias(symbol))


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
    declarations: dict[str, TypeDeclaration],
) -> SymbolIndex | None:
    """Visit complete interpolations in one pass through the expansion history.

    :param sequence: Directives immediately before their aliases and child bindings.
    :param history: Symbol identities in binding order, including overridden values.
    :param scopes: Lexical scope of each source occurrence.
    :param resolvers: Source coordinates and shared declaration identities.
    :param external: Names visible before any configuration definitions.
    :param declarations: Nominal types for references through prior aliases.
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
    initial = TargetScope("", external, declarations)
    for symbol in external.values():
        initial.add_binding(symbol, 0, root)
    active = {
        key: TargetScope(scopes[key].prefix, initial.bindings, declarations) for key in owners
    }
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
                scope.record_alias(item, symbol, root)
    return paths.freeze(tuple(targets.values()))


def resolve_target_members(state: InferenceState, targets: SymbolIndex) -> None:
    """Share host member identities without treating loader inputs as ordinary values.

    :param state: Configuration analysis before inferring the final field types.
    :param targets: Path references already resolved in source order.
    """
    paths = InferenceState(targets, state.declarations, state.options)
    for expression in targets.roots:
        for node in expression.walk():
            if selected := targets.resolve_node(node):
                paths.symbols[selected.symbol_id] = selected
        infer_expression(paths, expression)
    # Only newly discovered members belong to the ordinary analysis. Alias
    # types are specific to this directive and must not seed final inference.
    state.symbols.extend(paths.symbols[len(state.symbols) :])
    state.member_ids = paths.member_ids
    state.references.update(paths.references)

"""Apply the same uncertain file bindings to inference, navigation and completion.

Defines ``PendingImports``.
"""

from dataclasses import replace
from types import MappingProxyType

from lclang.config.analysis.expanded_declarations import Expansion, join_path
from lclang.config.analysis.import_graph import ImportGraph
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.symbols import UNKNOWN, Symbol


class PendingImports:
    """Identify declarations that a pending file may replace or shadow."""

    def __init__(self, graph: ImportGraph, scopes: list[Expansion]) -> None:
        """Order declarations and file introductions by their physical offset chains.

        :param graph: Resolved and pending introductions in expansion order.
        :param scopes: Lexical scopes indexed by document occurrence.
        """
        self.scopes = scopes
        self.open_scopes: dict[int, str] = {}
        self.positions: dict[int, tuple[int, ...]] = {0: ()}
        self.pending: dict[str, tuple[int, ...]] = {}
        for (owner, _), item in graph.edges.items():
            position = (*self.positions[owner], item.site.offset)
            if item.document_id is not None:
                self.positions[item.document_id] = position
            if item.status != "unresolved":
                continue
            scope = scopes[owner]
            if not item.alias:
                self.open_scopes[scope.scope_id] = scope.prefix
            path = join_path(scope.prefix, item.alias) if item.alias else scope.prefix
            self.pending[path] = position
        for scope in scopes[1:]:
            parent = scopes[scope.document.parent_id or 0]
            if parent.scope_id in self.open_scopes:
                self.open_scopes.setdefault(scope.scope_id, self.open_scopes[parent.scope_id])

    def can_replace(self, owner: int, name: str, symbol: Symbol | None) -> bool:
        """Check if a later include or closer namespace can change a binding.

        :param owner: Document containing the use or editor cursor.
        :param name: Referenced path in the absence of a binding.
        :param symbol: Selected declaration, if known.
        :returns: Whether resolving the pending source may change the target.
        """
        local = self.open_scopes.get(self.scopes[owner].scope_id)
        declared: tuple[int, ...] = ()
        if symbol is not None:
            name = symbol.qualified_name
            if symbol.document_id is not None and symbol.span is not None:
                declared = (*self.positions[symbol.document_id], symbol.span.start.offset)
        if local and not name.startswith(f"{local}."):
            return True
        parts = name.split(".")
        return any(
            self.pending.get(".".join(parts[:end]), ()) > declared for end in range(len(parts))
        )

    def defer_accesses(self, state: InferenceState) -> None:
        """Keep uncertain references unbound before propagating arrow constraints.

        :param state: Lexical references and type evidence for this analysis.
        """
        if not self.pending:
            return
        for identity, ref in state.references.items():
            if ref.kind == "member" or ref.symbol_id in state.scope.visibility:
                continue
            symbol = state.symbols[ref.symbol_id] if ref.symbol_id is not None else None
            if self.can_replace(ref.document_id, ref.name, symbol):
                state.deferred_accesses.add(identity)
                state.references[identity] = replace(ref, symbol_id=None)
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

    def get_visible_types(self, owner: int, state: InferenceState) -> list[Symbol]:
        """Keep candidate spellings without promising an unresolved type or signature.

        :param owner: Source instance used for the editor query.
        :param state: Completed analysis with inferred declaration types.
        :returns: Declaration table for queries in the selected document.
        """
        if not self.pending:
            return state.symbols
        visible = state.symbols.copy()
        for symbol in state.scope.bindings.values():
            if self.can_replace(owner, symbol.qualified_name, symbol):
                visible[symbol.symbol_id] = replace(symbol, type=UNKNOWN, description="")
        return visible

"""Immutable module dependency graph construction and queries.

Defines ``DependencyGraph``, ``build_dependency_graph``, ``build_module_dependency_graph``,
``build_definition_edges`` and ``internal_matches``.
"""

from __future__ import annotations

from collections.abc import Collection, Set
from dataclasses import dataclass
from typing import TYPE_CHECKING, overload

from lclang.error import LclEvaluationError, LclNameError, RuntimeErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.lang.common.identifiers import VarName
from lclang.lang.runtime.dependency.ast_dependency_analysis import analyze_scoped_dependencies
from lclang.lang.runtime.dependency.dependency_types import DependencyEdge, DependencyKind
from lclang.lang.runtime.dependency.qualified_dependency import collect_scoped_roots
from lclang.lang.runtime.module import Module

if TYPE_CHECKING:
    from lclang.lang.runtime.dependency.frame.frame_dependency_graph import FrameDependencyGraph
    from lclang.lang.runtime.frame import Frame


@guard_constructor(LclValidationError, RuntimeErrorCode.E41_DEPENDENCY_TRACE_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class DependencyGraph:
    """Represent ordered definitions and occurrence-preserving dependency edges.

    :param definitions: Unique non-empty local vertices in declaration order.
    :param edges: Ordered dependency occurrences owned by local definitions.
    :raises LclValidationError: If vertices repeat/are empty or an edge source is foreign.

    .. note::
       Targets may be external names and repeated edges are retained.
    """

    definitions: tuple[VarName, ...]
    edges: tuple[DependencyEdge, ...]

    @guard_failure(LclValidationError, RuntimeErrorCode.E41_DEPENDENCY_TRACE_NATIVE_FAILURE)
    def __post_init__(self) -> None:
        """Validate immutable graph ownership invariants.

        :raises LclValidationError: If definitions repeat/are empty or an edge is foreign.
        """
        local = {str(name) for name in self.definitions}
        if len(local) != len(self.definitions) or any(not name for name in local):
            raise LclValidationError(
                "dependency graph definitions must be unique and non-empty",
                code=RuntimeErrorCode.E41_DEPENDENCY_GRAPH_DEFINITIONS_MUST_BE_UNIQUE_AND_NON_EMPTY,
            )
        if any(str(edge.source) not in local for edge in self.edges):
            raise LclValidationError(
                "dependency edge source must be a local definition",
                code=RuntimeErrorCode.E41_DEPENDENCY_EDGE_SOURCE_MUST_BE_A_LOCAL_DEFINITION,
            )

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E41_DEPENDENCY_TRACE_NATIVE_FAILURE)
    def dependencies(
        self,
        source: str,
        kinds: Set[DependencyKind] | None = None,
    ) -> tuple[DependencyEdge, ...]:
        """Return ordered outgoing edges for one local definition.

        :param source: Local definition name to query.
        :param kinds: Optional accepted dependency classifications.
        :returns: Matching occurrence edges in graph order.
        :raises LclNameError: If *source* is not a local definition.

        .. note::
           An empty kind set intentionally selects no edges.
        """
        if source not in {str(name) for name in self.definitions}:
            raise LclNameError(
                f"unknown graph definition: {source}",
                code=RuntimeErrorCode.E41_UNKNOWN_GRAPH_DEFINITION,
            )
        return tuple(
            edge
            for edge in self.edges
            if str(edge.source) == source and internal_matches(edge, kinds)
        )

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E41_DEPENDENCY_TRACE_NATIVE_FAILURE)
    def dependants(
        self,
        target: str,
        kinds: Set[DependencyKind] | None = None,
    ) -> tuple[DependencyEdge, ...]:
        """Return ordered incoming edges for a local or external target.

        :param target: Referenced name to query.
        :param kinds: Optional accepted dependency classifications.
        :returns: Matching occurrence edges in graph order.

        .. note::
           An unreferenced or external name is a valid query and may return empty.
        """
        return tuple(
            edge
            for edge in self.edges
            if str(edge.target) == target and internal_matches(edge, kinds)
        )

    @property
    @guard_failure(LclEvaluationError, RuntimeErrorCode.E41_DEPENDENCY_TRACE_NATIVE_FAILURE)
    def external_names(self) -> tuple[VarName, ...]:
        """Return unique non-local targets in first-occurrence order.

        :returns: External variable names without duplicates.

        .. note::
           Classification does not affect external-name membership.
        """
        local = {str(name) for name in self.definitions}
        seen: set[str] = set()
        result: list[VarName] = []
        for edge in self.edges:
            target = str(edge.target)
            if target not in local and target not in seen:
                seen.add(target)
                result.append(edge.target)
        return tuple(result)


@overload
def build_dependency_graph(  # noqa: D418
    source: Module,
    *,
    scoped_names: Collection[str] | None = None,
) -> DependencyGraph:
    """Type the name-only Module graph overload.

    :param source: Immutable Module definition snapshot.
    :param scoped_names: Optional known qualified bindings.
    :returns: Occurrence-preserving Module dependency graph.
    """
    ...


@overload
def build_dependency_graph(  # noqa: D418
    source: Frame,
    *,
    scoped_names: Collection[str] | None = None,
) -> FrameDependencyGraph:
    """Type the hierarchy-aware Frame graph overload.

    :param source: Child-most Frame to inspect structurally.
    :param scoped_names: Ignored Module-analysis context for signature parity.
    :returns: Qualified hierarchy dependency graph.
    """
    ...


@guard_failure(LclEvaluationError, RuntimeErrorCode.E41_DEPENDENCY_TRACE_NATIVE_FAILURE)
def build_dependency_graph(
    source: Module | Frame,
    *,
    scoped_names: Collection[str] | None = None,
) -> DependencyGraph | FrameDependencyGraph:
    """Analyze a Module or resolve a complete Frame hierarchy graph.

    :param source: Immutable Module or runtime Frame to inspect without evaluation.
    :param scoped_names: Optional known qualified names for Module analysis.
    :returns: Name-only Module graph or qualified Frame dependency graph.
    :raises LclValidationError: If *source* is neither a Module nor a Frame.

    .. note::
       Frame construction snapshots syntax, value names, and lookup paths only.
    """
    if isinstance(source, Module):
        return build_module_dependency_graph(source, scoped_names=scoped_names)
    from lclang.lang.runtime.frame import Frame

    if isinstance(source, Frame):
        from lclang.lang.runtime.dependency.frame.frame_graph_builder import (
            build_frame_dependency_graph,
        )

        return build_frame_dependency_graph(source)
    raise LclValidationError(
        "dependency graph source must be a Module or Frame",
        code=RuntimeErrorCode.E41_DEPENDENCY_GRAPH_SOURCE_MUST_BE_A_MODULE_OR_FRAME,
    )


@guard_failure(LclEvaluationError, RuntimeErrorCode.E41_DEPENDENCY_TRACE_NATIVE_FAILURE)
def build_module_dependency_graph(
    module: Module,
    *,
    scoped_names: Collection[str] | None = None,
) -> DependencyGraph:
    """Analyze every Module definition into one immutable graph.

    :param module: Immutable semantic definition snapshot to analyze.
    :param scoped_names: Optional known qualified names used to join attribute chains.
    :returns: Ordered vertices and one edge per free-name occurrence.

    .. note::
       Construction is pure and does not resolve host or parent names.
    """
    definitions = tuple(VarName(name) for name in module.definitions)
    roots = collect_scoped_roots(module.definitions if scoped_names is None else scoped_names)
    edges = tuple(
        edge for name in definitions for edge in build_definition_edges(module, name, roots)
    )
    return DependencyGraph(definitions, edges)


def build_definition_edges(
    module: Module, name: str, roots: Set[str]
) -> tuple[DependencyEdge, ...]:
    """Resolve a single definition without scanning unrelated declarations.

    :param module: Owning definition table.
    :param name: Existing definition selected by the caller.
    :param roots: Qualified roots visible at the start of analysis.
    :returns: One edge for each free occurrence, in evaluation order.
    """
    return tuple(
        DependencyEdge(VarName(name), reference.name, reference.kind, reference.span)
        for reference in analyze_scoped_dependencies(module.definitions[name], roots)
    )


def internal_matches(
    edge: DependencyEdge,
    kinds: Set[DependencyKind] | None,
) -> bool:
    """Return whether one edge passes an optional kind filter.

    :param edge: Dependency occurrence being considered.
    :param kinds: Accepted kinds, or ``None`` to accept every kind.
    :returns: Whether the occurrence is selected.
    """
    return kinds is None or edge.kind in kinds

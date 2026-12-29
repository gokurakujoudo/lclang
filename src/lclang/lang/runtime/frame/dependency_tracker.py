# Shared implementation modules intentionally access owner state.
# pyright: reportPrivateUsage=false

"""Static and observed dependencies from one evaluation.

Defines ``DefinitionEvidence``, ``DependencyTracker`` and ``get_dependency_snapshot``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from lclang.error import LclEvaluationError, RuntimeErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure

if TYPE_CHECKING:
    from lclang.lang.runtime.frame.frame import Frame


from lclang.error import LclNameError
from lclang.lang.common.identifiers import VarName
from lclang.lang.engine.evaluator.name_resolver import Resolver
from lclang.lang.runtime.dependency.dependency_reconciliation import reconcile_dependency_edges
from lclang.lang.runtime.dependency.dependency_snapshot import DependencySnapshot
from lclang.lang.runtime.dependency.dependency_trace import DependencyTrace, TracingResolver
from lclang.lang.runtime.dependency.dependency_types import DependencyEdge
from lclang.lang.runtime.dependency.module_dependency_graph import build_definition_edges
from lclang.lang.runtime.dependency.qualified_dependency import collect_scoped_roots
from lclang.lang.runtime.frame.binding_lookup import select_binding
from lclang.lang.runtime.module import Module


@dataclass(frozen=True, slots=True)
class DefinitionEvidence:
    """Pair the scope at evaluation start with observations from that computation.

    :param static: Predicted edges, unaffected by later host updates.
    :param trace: Live observations, including reads by a returned closure.
    """

    static: tuple[DependencyEdge, ...]
    trace: DependencyTrace


@guard_constructor(LclValidationError, RuntimeErrorCode.E34_DEPENDENCY_SNAPSHOT_NATIVE_FAILURE)
class DependencyTracker:
    """Match the current scope or a cached outcome to its dependency evidence.

    .. note::
       The cache publishes a trace in the same entry as its value or failure.
    """

    def __init__(self, module: Module, scoped_names: tuple[str, ...] = ()) -> None:
        """Index visible names without inspecting unused definitions.

        :param module: Definition snapshot owned by the Frame.
        :param scoped_names: Effective qualified names visible from the Frame.
        """
        self.module = module
        self.roots = collect_scoped_roots(scoped_names)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E34_DEPENDENCY_SNAPSHOT_NATIVE_FAILURE)
    def stage(
        self,
        name: str,
        parent: Resolver,
    ) -> tuple[DefinitionEvidence, TracingResolver]:
        """Capture the static scope before evaluation can yield to another task.

        :param name: Definition about to be evaluated.
        :param parent: Resolver that performs actual lookup.
        :returns: Unpublished evidence and a resolver writing to its trace.
        """
        trace = DependencyTrace(VarName(name))
        static = build_definition_edges(self.module, name, self.roots)
        return DefinitionEvidence(static, trace), TracingResolver(trace, parent)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E34_DEPENDENCY_SNAPSHOT_NATIVE_FAILURE)
    def snapshot(self, name: str, evidence: DefinitionEvidence | None) -> DependencySnapshot:
        """Combine static and committed runtime evidence.

        :param name: Existing module definition selected by the owner.
        :param evidence: Evidence from the cached entry, if the owner published one.
        :returns: Immutable reconciled dependency snapshot.
        """
        if evidence is None:
            static_edges = build_definition_edges(self.module, name, self.roots)
            dynamic_edges: tuple[DependencyEdge, ...] = ()
        else:
            static_edges = evidence.static
            dynamic_edges = evidence.trace.edges
        reconciliation = reconcile_dependency_edges(static_edges, dynamic_edges)
        return DependencySnapshot(
            VarName(name),
            static_edges,
            dynamic_edges,
            reconciliation,
        )


@guard_failure(LclEvaluationError, RuntimeErrorCode.E34_DEPENDENCY_SNAPSHOT_NATIVE_FAILURE)
def get_dependency_snapshot(frame: Frame, name: str) -> DependencySnapshot:
    """Dispatch a snapshot query to the selected definition owner.

    :param frame: Requesting scope, which may inherit the definition.
    :param name: Candidate local or inherited name.
    :returns: Dependency evidence from the owner's tracker.
    :raises LclValidationError: If the name is empty.
    :raises LclEvaluationError: If a host value or namespace was selected.
    :raises LclNameError: If no owner exists.
    :raises LclClosedFrameError: If the requester or owner is closing.
    """
    frame._cache.ensure_open(None)
    if not name:
        raise LclValidationError(
            "variable name cannot be empty", code=RuntimeErrorCode.E34_VARIABLE_NAME_CANNOT_BE_EMPTY
        )
    selected = select_binding(frame, name)
    owner = selected.owner
    if owner is None:
        raise LclNameError(f"unknown variable: {name}", code=RuntimeErrorCode.E34_UNKNOWN_VARIABLE)
    owner._cache.ensure_open(None)
    if selected.kind == "proxy":
        raise LclEvaluationError(
            f"Frame proxy has no dependency snapshot: {name}",
            code=RuntimeErrorCode.E34_FRAME_PROXY_HAS_NO_DEPENDENCY_SNAPSHOT,
        )
    if selected.get_definition(name) is not None:
        cached = owner._cache.lookup(name)
        return owner._dependencies.snapshot(name, cached.evidence if cached else None)
    raise LclEvaluationError(
        f"host binding has no dependency snapshot: {name}",
        code=RuntimeErrorCode.E34_HOST_BINDING_HAS_NO_DEPENDENCY_SNAPSHOT,
    )

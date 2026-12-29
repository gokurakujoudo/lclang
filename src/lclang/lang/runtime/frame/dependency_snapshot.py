# Shared implementation modules intentionally access owner state.
# pyright: reportPrivateUsage=false

"""Static and observed dependencies from one evaluation.

Defines ``DefinitionEvidence``, ``InternalFrameDependencies`` and ``dependency_snapshot``.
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
class InternalFrameDependencies:
    """Index the visible scoped names and own published evidence for one Frame.

    .. note::
       Traces are staged separately and published only after evaluation commits.
    """

    def __init__(self, module: Module, scoped_names: tuple[str, ...] = ()) -> None:
        """Index visible names without inspecting unused definitions.

        :param module: Definition snapshot owned by the Frame.
        :param scoped_names: Effective qualified names visible from the Frame.
        """
        self.module = module
        self.roots = collect_scoped_roots(scoped_names)
        self.published: dict[str, DefinitionEvidence] = {}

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
    def publish(self, name: str, evidence: DefinitionEvidence) -> None:
        """Replace committed runtime evidence for one definition.

        :param name: Definition whose evaluation committed.
        :param evidence: Static edges and observations for this outcome.
        """
        self.published[name] = evidence

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E34_DEPENDENCY_SNAPSHOT_NATIVE_FAILURE)
    def snapshot(self, name: str) -> DependencySnapshot:
        """Combine static and committed runtime evidence.

        :param name: Existing module definition selected by the owner.
        :returns: Immutable reconciled dependency snapshot.
        """
        evidence = self.published.get(name)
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
    def clear(self) -> None:
        """Discard all committed runtime observations."""
        self.published.clear()


@guard_failure(LclEvaluationError, RuntimeErrorCode.E34_DEPENDENCY_SNAPSHOT_NATIVE_FAILURE)
def dependency_snapshot(frame: Frame, name: str) -> DependencySnapshot:
    """Return point-in-time dependency evidence for one owned definition.

    :param frame: Concrete Frame providing the operation state.
    :param name: Non-empty definition name to inspect.
    :returns: Immutable static, dynamic, and reconciled edge evidence.
    :raises LclValidationError: If *name* is empty.
    :raises LclEvaluationError: If *name* selects a host binding.
    :raises LclNameError: If *name* is absent from the Frame hierarchy.
    :raises LclClosedFrameError: If this Frame is closing or closed.

    .. note::
       Parent definitions are inspected in their owning parent Frame.
    """
    frame._lifecycle.ensure_open(None)
    if not name:
        raise LclValidationError(
            "variable name cannot be empty", code=RuntimeErrorCode.E34_VARIABLE_NAME_CANNOT_BE_EMPTY
        )
    selected = select_binding(frame, name)
    owner = selected.owner
    if owner is None:
        raise LclNameError(f"unknown variable: {name}", code=RuntimeErrorCode.E34_UNKNOWN_VARIABLE)
    owner._lifecycle.ensure_open(None)
    if selected.kind == "proxy":
        raise LclEvaluationError(
            f"Frame proxy has no dependency snapshot: {name}",
            code=RuntimeErrorCode.E34_FRAME_PROXY_HAS_NO_DEPENDENCY_SNAPSHOT,
        )
    if selected.kind != "host" and name in owner.module.definitions:
        return owner._dependencies.snapshot(name)
    raise LclEvaluationError(
        f"host binding has no dependency snapshot: {name}",
        code=RuntimeErrorCode.E34_HOST_BINDING_HAS_NO_DEPENDENCY_SNAPSHOT,
    )

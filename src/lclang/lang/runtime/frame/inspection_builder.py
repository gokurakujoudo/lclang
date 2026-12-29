# Shared implementation modules intentionally access owner state.
# pyright: reportPrivateUsage=false

"""Pure construction of name-deduplicated variable inspection trees.

Defines ``build_inspection_tree``, ``inspect_cache``, ``inspect_variable``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from lclang.error import LclEvaluationError, LclNameError, RuntimeErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_failure
from lclang.lang.common.identifiers import VarName
from lclang.lang.runtime.dependency.ast_dependency_analysis import analyze_dependencies
from lclang.lang.runtime.frame.binding_lookup import (
    hierarchy_binding_names,
    is_name_masked,
    select_binding,
)
from lclang.lang.runtime.frame.cache_lifecycle import CachedFailure, CachedValue
from lclang.lang.runtime.frame.scoped_proxy import FrameProxy
from lclang.lang.runtime.frame.variable_inspection import (
    VariableInspectionStatus,
    VariableInspectionTree,
)

if TYPE_CHECKING:
    from lclang.lang.runtime.frame.frame import Frame


@guard_failure(LclEvaluationError, RuntimeErrorCode.E51_VARIABLE_INSPECTION_NATIVE_FAILURE)
def build_inspection_tree(
    origin: Frame,
    name: str,
    ancestors: frozenset[tuple[int, str]],
) -> VariableInspectionTree:
    """Build one lookup node and recursively inspect its static dependencies.

    :param origin: Frame where this name lookup begins.
    :param name: Requested non-empty variable name.
    :param ancestors: Owner/name pairs already expanded on the current branch.
    :returns: One detached inspection node with first-seen unique direct children.
    :raises LclValidationError: If the Frame parent object graph cycles.
    :raises LclClosedFrameError: If a selected owner is closing or closed.

    .. note::
       Ancestors are path-local so duplicate variables on sibling branches expand.
    """
    selected = select_binding(origin, name)
    owner, path = selected.owner, list(selected.path)
    masked = is_name_masked(origin, name)
    if owner is None:
        return VariableInspectionTree(
            VarName(name),
            VariableInspectionStatus.NOT_EVALUATED,
            None,
            path,
            origin,
            None,
            LclNameError(f"unknown variable: {name}", code=RuntimeErrorCode.E51_UNKNOWN_VARIABLE),
            [],
            masked,
        )
    owner._cache.ensure_open(None)
    if selected.kind == "proxy":
        return VariableInspectionTree(
            VarName(name),
            VariableInspectionStatus.FRAME_PROXY,
            selected.get_definition(name),
            path,
            owner,
            FrameProxy(origin, tuple(name.split("."))),
            None,
            [],
            masked,
        )
    definition = selected.get_definition(name)
    if definition is None:
        status = (
            VariableInspectionStatus.NATIVE_PROVIDED
            if owner.native_values
            else VariableInspectionStatus.EXTERNAL_PROVIDED
        )
        return VariableInspectionTree(
            VarName(name),
            status,
            None,
            path,
            owner,
            owner.values[name],
            None,
            [],
            masked,
        )
    status, value, error = inspect_cache(owner, name)
    key = (id(owner), name)
    dependencies: list[VariableInspectionTree] = []
    if key not in ancestors:
        next_ancestors = ancestors | {key}
        dependency_names = dict.fromkeys(
            str(reference.name)
            for reference in analyze_dependencies(
                definition,
                scoped_names=hierarchy_binding_names(owner),
            )
        )
        dependencies = [
            build_inspection_tree(owner, dependency_name, next_ancestors)
            for dependency_name in dependency_names
        ]
    return VariableInspectionTree(
        VarName(name),
        status,
        definition,
        path,
        owner,
        value,
        error,
        dependencies,
        masked,
    )


@guard_failure(LclEvaluationError, RuntimeErrorCode.E51_VARIABLE_INSPECTION_NATIVE_FAILURE)
def inspect_cache(
    owner: Frame,
    name: str,
) -> tuple[VariableInspectionStatus, object | None, Exception | None]:
    """Read the committed cache state for one definition without joining work.

    :param owner: Frame that owns the selected definition.
    :param name: Owned definition name.
    :returns: Status, current value, and current exception tuple.

    .. note::
       In-flight Tasks are intentionally ignored rather than joined or exposed.
    """
    entry = owner._cache.lookup(name)
    if isinstance(entry, CachedValue):
        return VariableInspectionStatus.CACHED, entry.value, None
    if isinstance(entry, CachedFailure):
        return VariableInspectionStatus.CACHED, None, entry.error
    return VariableInspectionStatus.NOT_EVALUATED, None, None


@guard_failure(LclEvaluationError, RuntimeErrorCode.E51_VARIABLE_INSPECTION_NATIVE_FAILURE)
def inspect_variable(frame: Frame, var_name: str) -> VariableInspectionTree:
    """Begin inspection with an empty ancestor set and no evaluation task.

    :param frame: Origin of the diagnostic path.
    :param var_name: Candidate name to validate before traversal.
    :returns: Tree built from syntax and published cache entries.
    :raises LclValidationError: If the name or hierarchy is invalid.
    :raises LclClosedFrameError: If a selected Frame is closing.
    """
    if not isinstance(var_name, str):
        raise LclValidationError(
            "variable name must be a string",
            code=RuntimeErrorCode.E51_VARIABLE_NAME_MUST_BE_A_STRING,
        )
    if not var_name:
        raise LclValidationError(
            "variable name cannot be empty", code=RuntimeErrorCode.E51_VARIABLE_NAME_CANNOT_BE_EMPTY
        )
    frame._cache.ensure_open(None)
    return build_inspection_tree(frame, var_name, frozenset())

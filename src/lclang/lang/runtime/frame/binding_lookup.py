# Shared implementation modules intentionally access owner state.
# pyright: reportPrivateUsage=false

"""Scoped Frame binding discovery and hierarchy validation.

Defines ``BindingKind``, ``ACTIVE_HOST_INPUTS``, ``local_binding_kind``, ``walk_hierarchy``,
``is_borrowed_result``, ``is_name_masked``,
``find_scoped_binding``, ``BindingSelection``, ``select_binding``, ``find_scoped_factory``,
``hierarchy_real_names``, ``hierarchy_binding_names``, ``validate_frame_hierarchy``,
``validate_mixin_tree``, ``select_named_binding``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from lclang.error import LclEvaluationError, RuntimeErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.lang.ast import LclAstNode
from lclang.lang.common.binding_declaration import get_override_marker
from lclang.lang.common.identifiers import FrameId
from lclang.lang.common.namespace_names import validate_namespace_conflicts
from lclang.lang.common.override_marker import RUNTIME_OVERRIDE

if TYPE_CHECKING:
    from lclang.lang.runtime.frame.frame import Frame

from lclang.lang.common.binding_declaration import is_frame_proxy, real_binding_names
from lclang.lang.common.binding_names import validate_real_conflicts
from lclang.utils.scoped_proxy import ScopedProxyFactory, scoped_proxy_factory

# Unitless lookup labels distinguish explicit overrides from ordinary values.
type BindingKind = Literal["real", "runtime", "host", "proxy", "factory"]

# One definition holds its actual host inputs until publication. A mixin may
# replace a binding during an await. Identity keys have no units, and retaining
# the objects prevents Python from reusing a key during that evaluation.
ACTIVE_HOST_INPUTS: ContextVar[dict[int, object] | None] = ContextVar(
    "lclang_host_inputs", default=None
)


@guard_failure(LclEvaluationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def local_binding_kind(frame: object, name: str) -> BindingKind | None:
    """Classify one local binding or inferred prefix.

    A definition wins over a local value. A runtime override selects a
    supplied host value or reserves the name for a later layer. Without
    a definition, an exact value wins over an inferred namespace.

    :param frame: Frame whose local mappings are inspected.
    :param name: Complete candidate name.
    :returns: ``real`` for an ordinary definition or value, ``host`` for a
        supplied override, ``runtime`` for a reservation, ``proxy`` for a
        namespace, ``factory`` for a scoped factory, or ``None`` for a miss.
    """
    scoped = cast("Frame", frame)
    if name in scoped.module.definitions:
        definition_value = scoped.module.definitions[name]
        if get_override_marker(definition_value) is RUNTIME_OVERRIDE:
            return "host" if name in scoped.values else "runtime"
        return "proxy" if is_frame_proxy(definition_value) else "real"
    if name in scoped.values:
        host_value = scoped.values[name]
        if scoped_proxy_factory(host_value) is not None:
            return "factory"
        return "proxy" if is_frame_proxy(host_value) else "real"
    prefix = f"{name}."
    if any(key.startswith(prefix) for key in scoped.module.definitions):
        return "proxy"
    if any(key.startswith(prefix) for key in scoped.values):
        return "proxy"
    return None


def walk_hierarchy(frame: object) -> Iterator[Frame]:
    """Yield one child-to-parent chain while rejecting mutable cycles.

    :param frame: Child-most Frame to traverse.
    :returns: Iterator over each distinct Frame in lookup order.
    :raises LclValidationError: If the parent graph contains a cycle.
    """
    current: Frame | None = cast("Frame", frame)
    seen: set[int] = set()
    while current is not None:
        identity = id(current)
        if identity in seen:
            raise LclValidationError(
                "Frame parent cycle detected", code=RuntimeErrorCode.E32_FRAME_PARENT_CYCLE_DETECTED
            )
        seen.add(identity)
        yield current
        current = current.parent


def is_borrowed_result(frame: Frame, result: object) -> bool:
    """Check the origin of a new snapshot before its binding can change.

    :param frame: Frame about to publish a definition result.
    :param result: Actual result, compared by identity without calling user code.
    :returns: Whether a host, ancestor or active defaults Frame holds this object.
    """
    from lclang.lang.runtime.frame.default_frame_scope import default_frame_for

    identity = id(result)
    for owner in walk_hierarchy(frame):
        if identity in owner._host_ids or owner._cache.has_acquired(identity):
            return True
    defaults = default_frame_for(frame)
    return defaults is not None and (
        identity in defaults._host_ids or defaults._cache.has_acquired(identity)
    )


@guard_failure(LclEvaluationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def is_name_masked(frame: object, name: str) -> bool:
    """Report whether any effective hierarchy layer masks one exact name.

    :param frame: Child-most Frame to inspect.
    :param name: Normalized exact binding name.
    :returns: Whether the name is marked in any visible layer.
    """
    from lclang.lang.runtime.frame.default_frame_scope import default_frame_for

    defaults = default_frame_for(cast("Frame", frame))
    return any(name in current.masked_names for current in walk_hierarchy(frame)) or (
        defaults is not None and name in defaults.masked_names
    )


@guard_failure(LclEvaluationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def find_scoped_binding(frame: object, name: str) -> tuple[Frame | None, BindingKind | None]:
    """Find the nearest real binding or proxy prefix.

    :param frame: Requesting Frame.
    :param name: Complete flat or prefix name.
    :returns: Selected owner and binding kind.
    """
    selected = select_binding(frame, name)
    return selected.owner, selected.kind


@guard_constructor(LclValidationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class BindingSelection:
    """Retain one operation's selected binding without caching hierarchy state.

    :param owner: Selected Frame, or None for a missing binding.
    :param kind: Local classification from :func:`local_binding_kind`, or None.
    :param path: Child-to-owner diagnostic identifiers, or the full missing path.
    """

    owner: Frame | None
    kind: BindingKind | None
    path: tuple[FrameId, ...]

    def get_definition(self, name: str) -> LclAstNode | None:
        """Read the chosen syntax without walking the parent chain again.

        :param name: Name used to make this selection.
        :returns: The defining node, or ``None`` for host values and misses.
        """
        if self.owner is None or self.kind == "host":
            return None
        return self.owner.module.definitions.get(name)


@guard_failure(LclEvaluationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def select_binding(frame: object, name: str) -> BindingSelection:
    """Scan a hierarchy once, preferring concrete bindings to inferred proxies.

    :param frame: Requesting Frame whose hierarchy is inspected.
    :param name: Complete normalized binding name.
    :returns: Owner, kind and diagnostic path for this operation only.
    :raises LclValidationError: If mutable parents form a cycle.
    """
    inferred: BindingSelection | None = None
    reservation: BindingSelection | None = None
    path: list[FrameId] = []
    for layer in walk_hierarchy(frame):
        current = layer
        path.append(current.frame_id)
        kind = local_binding_kind(current, name)
        if kind == "runtime":
            if reservation is None:
                reservation = BindingSelection(current, kind, tuple(path))
        elif kind == "proxy":
            if name in current.module.namespace_names:
                return BindingSelection(current, kind, tuple(path))
            if inferred is None:
                inferred = BindingSelection(current, kind, tuple(path))
        elif kind is not None:
            return BindingSelection(current, kind, tuple(path))
    if inferred is not None and reservation is None:
        return inferred
    from lclang.lang.runtime.frame.default_frame_scope import default_frame_for

    defaults = default_frame_for(cast("Frame", frame))
    if defaults is not None:
        prefixes = [".".join(name.split(".")[:index]) for index in range(1, len(name.split(".")))]
        blocked = any(
            local_binding_kind(owner, prefix) in {"real", "factory"}
            for owner in walk_hierarchy(frame)
            for prefix in prefixes
        )
        if not blocked and (kind := local_binding_kind(defaults, name)) is not None:
            return BindingSelection(defaults, kind, (*path, defaults.frame_id))
    return reservation if reservation is not None else BindingSelection(None, None, tuple(path))


@guard_failure(LclEvaluationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def find_scoped_factory(frame: object, name: str) -> ScopedProxyFactory | None:
    """Return the selected factory for one exact scoped utility binding.

    :param frame: Owner selected by :func:`find_scoped_binding`.
    :param name: Complete exact utility binding name.
    :returns: Scoped factory or ``None``.
    """
    scoped = cast("Frame", frame)
    return cast(ScopedProxyFactory, scoped.values[name])


@guard_failure(LclEvaluationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def hierarchy_real_names(
    frame: object,
    replacement: tuple[object, Mapping[str, object]] | None = None,
) -> tuple[str, ...]:
    """Collect effective real names through one Frame chain.

    :param frame: Child-most Frame to inspect.
    :param replacement: Optional prospective values for one owner.
    :returns: Real names in child-to-parent order.
    """
    result: list[str] = []
    for current in walk_hierarchy(frame):
        values = (
            replacement[1]
            if replacement is not None and current is replacement[0]
            else current.values
        )
        result.extend(real_binding_names(current.module.definitions, values))
    return tuple(result)


@guard_failure(LclEvaluationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def hierarchy_binding_names(frame: object) -> tuple[str, ...]:
    """Collect all names visible from one Frame.

    :param frame: Child-most Frame.
    :returns: Definition and value names in hierarchy order.
    """
    result: list[str] = []
    for current in walk_hierarchy(frame):
        result.extend(current.module.definitions)
        result.extend(name for name in current.values if name not in current.module.definitions)
    from lclang.lang.runtime.frame.default_frame_scope import default_frame_for

    defaults = default_frame_for(cast("Frame", frame))
    if defaults is not None:
        result.extend(
            name
            for name in (*defaults.module.definitions, *defaults.values)
            if name not in result and select_binding(frame, name).owner is not None
        )
    return tuple(result)


@guard_failure(LclValidationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def validate_frame_hierarchy(frame: object) -> None:
    """Reject scoped real-value conflicts in one hierarchy.

    :param frame: Child-most effective Frame.
    :raises LclValidationError: If real ancestor/descendant keys coexist.
    """
    names = hierarchy_real_names(frame)
    validate_real_conflicts(names)
    validate_namespace_conflicts(
        (name for owner in walk_hierarchy(frame) for name in owner.module.namespace_names),
        names,
    )


@guard_failure(LclValidationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def validate_mixin_tree(frame: object, values: Mapping[str, object]) -> tuple[Frame, ...]:
    """Validate a prospective mixin against every live descendant.

    :param frame: Frame receiving the update.
    :param values: Complete prospective local values.
    :returns: Open Frames whose visible names change together on commit.
    :raises LclValidationError: If any affected hierarchy would conflict.
    """
    affected: list[Frame] = []
    pending = [cast("Frame", frame)]
    while pending:
        current = pending.pop()
        lifecycle = current._cache
        if bool(getattr(lifecycle, "closing", False) or getattr(lifecycle, "closed", False)):
            continue
        names = hierarchy_real_names(current, (frame, values))
        validate_real_conflicts(names)
        validate_namespace_conflicts(
            (name for owner in walk_hierarchy(current) for name in owner.module.namespace_names),
            names,
        )
        affected.append(current)
        pending.extend(tuple(current._children))
    return tuple(affected)


@guard_failure(LclEvaluationError, RuntimeErrorCode.E32_BINDING_LOOKUP_NATIVE_FAILURE)
def select_named_binding(frame: object, name: str) -> BindingSelection:
    """Validate the name before a public ownership or definition query.

    :param frame: Requesting Frame.
    :param name: Candidate name for the hierarchy lookup.
    :returns: The single selection used for this query.
    :raises LclValidationError: If *name* is empty.
    """
    if not name:
        raise LclValidationError(
            "variable name cannot be empty", code=RuntimeErrorCode.E32_VARIABLE_NAME_CANNOT_BE_EMPTY
        )
    return select_binding(frame, name)

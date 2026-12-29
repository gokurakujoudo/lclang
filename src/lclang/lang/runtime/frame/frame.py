"""Concrete Frame state and public lifecycle/evaluation entry points.

Defines ``Frame``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType, TracebackType
from typing import Self
from weakref import WeakSet

from lclang.error import LclEvaluationError, LclNameError, RuntimeErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.failure_aggregation import combine_failures
from lclang.error.operation_guard import guard_async_failure, guard_constructor, guard_failure
from lclang.lang.ast import LclAstNode
from lclang.lang.common.binding_names import validate_binding_names
from lclang.lang.common.identifiers import FrameId, VarName
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.runtime.dependency.dependency_snapshot import DependencySnapshot
from lclang.lang.runtime.frame.binding_evaluation import (
    evaluate_definition,
    evaluate_expression,
    get_resolved,
    get_value,
    resolve_name,
)
from lclang.lang.runtime.frame.binding_lookup import (
    hierarchy_binding_names,
    is_name_masked,
    select_binding,
    select_named_binding,
    validate_frame_hierarchy,
)
from lclang.lang.runtime.frame.binding_masking import scope_binding_mask, scope_owner_observers
from lclang.lang.runtime.frame.cache_lifecycle import FrameCache
from lclang.lang.runtime.frame.dependency_tracker import (
    DependencyTracker,
    get_dependency_snapshot,
)
from lclang.lang.runtime.frame.evaluation_limit import EvaluationLimits
from lclang.lang.runtime.frame.fallback_marker import NO_FALLBACK
from lclang.lang.runtime.frame.host_binding import update_host_bindings
from lclang.lang.runtime.frame.inspection_builder import inspect_variable
from lclang.lang.runtime.frame.variable_inspection import (
    VariableInspectionTree,
)
from lclang.lang.runtime.module import Module
from lclang.utils.binding_mask import normalize_masked_mapping, normalize_masked_names


@guard_constructor(LclValidationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
class Frame:
    """Cache lazy evaluations for one runtime module instance.

    :param module: Immutable local definition snapshot.
    :param frame_id: Optional identifier, defaulting to ``frame-<module name>``.
    :param values: Optional initial host bindings copied at construction time.
    :param parent: Optional ancestor used after local definitions and bindings.
    :param limits: Optional resource ceilings, or stable defaults when omitted.
    :param native_values: Whether local host bindings are canonical lclang values.
    :param masked_names: Additional binding names to redact, including inherited names.
    :raises LclValidationError: If an optional identifier or native flag has the wrong type.
    :raises LclValidationError: If *frame_id* or any host binding name is empty.

    .. note::
       Tasks can share a Frame within one event loop. Each definition runs and
       caches its result in the Frame that declares it. Closing a child leaves
       its parent open.
    """

    def __init__(
        self,
        module: Module,
        frame_id: FrameId | str | None = None,
        *,
        values: Mapping[str, object] | None = None,
        parent: Frame | None = None,
        limits: EvaluationLimits | None = None,
        native_values: bool = False,
        masked_names: Iterable[str] = (),
    ) -> None:
        """Create an empty result cache over immutable inputs.

        :param module: Immutable local definition snapshot.
        :param frame_id: Optional string identifier or nominal Frame identifier.
        :param values: Optional initial host bindings copied at construction time.
        :param parent: Optional ancestor used after local definitions and bindings.
        :param limits: Optional resource ceilings, or defaults when omitted.
        :param native_values: Whether local host bindings are canonical lclang values.
        :param masked_names: Additional normalized local names to redact.
        :returns: ``None`` after independent runtime state is initialized.
        :raises LclValidationError: If *frame_id* or *native_values* has the wrong type.
        :raises LclValidationError: If the effective ID or a host binding name is empty.

        .. note::
           Omitting *frame_id* derives ``frame-<module name>`` deterministically.
        """
        if frame_id is not None and not isinstance(frame_id, str):
            raise LclValidationError(
                "frame identifier must be a string",
                code=RuntimeErrorCode.E31_FRAME_IDENTIFIER_MUST_BE_A_STRING,
            )
        if not isinstance(native_values, bool):
            raise LclValidationError(
                "native-values flag must be Boolean",
                code=RuntimeErrorCode.E31_NATIVE_VALUES_FLAG_MUST_BE_BOOLEAN,
            )
        effective_id = FrameId(f"frame-{module.name}") if frame_id is None else FrameId(frame_id)
        if not effective_id:
            raise LclValidationError(
                "frame identifier cannot be empty",
                code=RuntimeErrorCode.E31_FRAME_IDENTIFIER_CANNOT_BE_EMPTY,
            )
        raw_values: Mapping[str, object] = {} if values is None else values
        if any(not isinstance(name, str) for name in raw_values):
            raise LclValidationError(
                "host binding names must be strings",
                code=RuntimeErrorCode.E31_FRAME_IDENTIFIER_MUST_BE_A_STRING,
            )
        snapshot, value_masks = normalize_masked_mapping(raw_values)
        if any(not name for name in snapshot):
            raise LclValidationError(
                "host binding name cannot be empty",
                code=RuntimeErrorCode.E31_FRAME_IDENTIFIER_CANNOT_BE_EMPTY,
            )
        validate_binding_names(snapshot)
        explicit_masks = normalize_masked_names(masked_names)
        validate_binding_names(explicit_masks)
        self.module = module
        self.frame_id = effective_id
        self._values = snapshot
        self._host_ids = set(map(id, snapshot.values()))
        self.values: Mapping[str, object] = MappingProxyType(self._values)
        self.masked_names = frozenset(module.masked_names | value_masks | explicit_masks)
        self.parent = parent
        self._children: WeakSet[Frame] = WeakSet()
        self.limits = EvaluationLimits() if limits is None else limits
        self.native_values = native_values
        self._default_frame: Frame | None = None
        validate_frame_hierarchy(self)
        self._dependencies = DependencyTracker(module, hierarchy_binding_names(self))
        self._cache = FrameCache()
        if parent is not None:
            parent._children.add(self)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def recalculate(self, name: str) -> object:
        """Explicitly refresh one owned definition snapshot.

        :param name: Non-empty definition name to refresh.
        :returns: Newly evaluated result after its atomic cache commit.
        :raises LclValidationError: If *name* is empty.
        :raises LclEvaluationError: If *name* selects a host binding or fails.
        :raises LclNameError: If *name* is absent from the Frame hierarchy.

        .. note::
           Cached dependants and the previous snapshot are never invalidated.
        """
        self._cache.ensure_open(None)
        if not name:
            raise LclValidationError(
                "variable name cannot be empty",
                code=RuntimeErrorCode.E31_FRAME_IDENTIFIER_CANNOT_BE_EMPTY,
            )
        selected = select_binding(self, name)
        owner = selected.owner
        if owner is None:
            raise LclNameError(
                f"unknown variable: {name}", code=RuntimeErrorCode.E31_UNKNOWN_VARIABLE
            )
        owner._cache.ensure_open(None)
        if selected.kind == "proxy":
            raise LclEvaluationError(
                f"Frame proxy cannot be recalculated: {name}",
                code=RuntimeErrorCode.E31_FRAME_PROXY_CANNOT_BE_RECALCULATED,
            )
        if selected.get_definition(name) is None:
            raise LclEvaluationError(
                f"host binding cannot be recalculated: {name}",
                code=RuntimeErrorCode.E31_HOST_BINDING_CANNOT_BE_RECALCULATED,
            )
        with scope_binding_mask(is_name_masked(self, name)), scope_owner_observers(owner, name):
            return await owner._cache.tasks.refresh(
                name,
                owner.evaluate_definition,
                lambda: owner._cache.ensure_open(None),
            )

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    def derive(
        self,
        module: Module,
        values: dict[str, object] = {},  # noqa: B006
        *,
        masked_names: Iterable[str] = (),
    ) -> Frame:
        """Create a fresh child Frame borrowing this Frame as its parent.

        :param module: Immutable child definitions and nominal child identifier.
        :param values: Local host bindings copied into the child.
        :param masked_names: Additional normalized hierarchy names to redact.
        :returns: Independent child Frame whose parent is this Frame.
        :raises LclValidationError: If *module* is not a Module or *values* is not a dict.
        :raises LclValidationError: If a local host-binding name is empty.

        .. note::
           The default and caller dictionary are never mutated or retained;
           Frame construction always snapshots the mapping.
           Prefer entering the returned child with ``async with`` so its owned
           state closes while this borrowed parent remains open.
        """
        from lclang.lang.runtime.frame.frame import Frame

        if not isinstance(module, Module):
            raise LclValidationError(
                "derived frame module must be a Module",
                code=RuntimeErrorCode.E31_DERIVED_FRAME_MODULE_MUST_BE_A_MODULE,
            )
        if not isinstance(values, dict):
            raise LclValidationError(
                "derived frame values must be a dictionary",
                code=RuntimeErrorCode.E31_DERIVED_FRAME_VALUES_MUST_BE_A_DICTIONARY,
            )
        return Frame(
            module,
            FrameId(str(module.name)),
            values=values,
            parent=self,
            masked_names=masked_names,
        )

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    def has(self, name: str) -> bool:
        """Report whether the hierarchy resolves a name.

        :param name: Non-empty definition or host-value name.
        :returns: ``True`` when recursive lookup selects any binding.
        :raises LclValidationError: If *name* is empty.

        .. note::
           Presence inspection never evaluates or caches a definition or value.
        """
        return select_named_binding(self, name).owner is not None

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    def is_masked(self, name: str) -> bool:
        """Report whether the hierarchy marks one exact normalized name.

        :param name: Non-empty binding name to inspect without evaluation.
        :returns: Whether any effective layer marks *name*.
        :raises LclValidationError: If *name* is empty.
        """
        if not name:
            raise LclValidationError(
                "variable name cannot be empty",
                code=RuntimeErrorCode.E31_FRAME_IDENTIFIER_CANNOT_BE_EMPTY,
            )
        return is_name_masked(self, name)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    def get_definition(self, name: str) -> LclAstNode | None:
        """Return the selected definition AST without evaluating it.

        :param name: Non-empty definition or host-value name.
        :returns: Nearest selected definition, or ``None`` for a value/miss.
        :raises LclValidationError: If *name* is empty.

        .. note::
           A nearer host value masks an ancestor definition with the same name.
        """
        return select_named_binding(self, name).get_definition(name)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def __aenter__(self) -> Self:
        """Enter an owned Frame lifecycle scope.

        :returns: The same open Frame for evaluation inside the scope.
        """
        return self

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def __aexit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the Frame when its asynchronous lifecycle scope exits.

        :param error_type: Exception type raised by the scope, when present.
        :param error: Exception raised by the scope, when present.
        :param traceback: Traceback associated with *error*, when present.
        :returns: ``None`` so an exception from the scope is never suppressed.
        :raises LclError: If an owned resource fails to close.
        :raises LclErrorGroup: If the body and cleanup both raise ordinary exceptions
            or several resources fail to close.
        :raises BaseException: If a control signal interrupts the body or cleanup.
            Cancellation retains a concurrent cleanup error as its cause.
        """
        try:
            await self.close()
        except BaseException as cleanup:
            failure = combine_failures(
                error, cleanup, code=RuntimeErrorCode.E36_SCOPE_CLEANUP_FAILURE
            )
            raise failure from failure.__cause__

    @property
    @guard_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    def closed(self) -> bool:
        """Return whether owned cleanup has completely settled.

        :returns: ``True`` only after the shared close Task finishes.

        .. note::
           Requests are rejected while closing even though this remains false.
        """
        return self._cache.closed

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def close(self) -> None:
        """Cancel owned work and release cached resources exactly once.

        :returns: ``None`` after the shared close outcome settles.
        :raises LclError: If an owned resource fails to close.
        :raises LclErrorGroup: If several resources raise ordinary exceptions.
        :raises BaseException: If cleanup raises a control signal such as cancellation.

        .. note::
           Cleanup closes each distinct cached object once, including values
           replaced by recalculation. Two names for the same object share that
           close. A host binding alone does not transfer ownership. Callers share
           one close task and its outcome, even if a caller stops waiting.
        """
        await self._cache.close()

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def get(self, name: str, fallback: object = NO_FALLBACK) -> object:
        """Resolve one local definition or host binding.

        :param name: Non-empty variable name to resolve.
        :param fallback: Value returned unchanged when *name* is absent.
        :returns: Cached or newly evaluated value, or the explicit fallback.
        :raises LclValidationError: If *name* is empty.
        :raises LclClosedFrameError: If closing has begun.
        :raises LclNameError: If no binding exists and fallback is ``NO_FALLBACK``.
        :raises Exception: If definition evaluation fails.

        .. note::
           Concurrent reads share one evaluation per name. Cancelling a reader
           leaves that evaluation running for the other readers. The Frame caches
           successful values and ordinary failure instances by name.
           A fallback is neither resolved nor cached and never replaces a
           failure from an existing definition.
        """
        return await get_value(self, name, fallback)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def evaluate(self, expr: str) -> object:
        """Evaluate one unnamed expression against this open Frame.

        :param expr: Complete LCL source expression.
        :returns: Fully resolved uncached result.
        :raises LclValidationError: If *expr* is not a string.
        :raises LclClosedFrameError: If Frame closing has begun.

        .. note::
           Named dependencies retain ordinary Frame caching while the root
           expression uses ``<expr>`` as its lexical ``lhs()`` owner.
        """
        return await evaluate_expression(self, expr)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def resolve(self, name: VarName, *, span: SourceSpan) -> object:
        """Resolve a name for the language evaluator.

        :param name: Variable requested by a semantic name node.
        :param span: Requesting source range for missing-name diagnostics.
        :returns: Cached or newly evaluated value.
        :raises LclNameError: If no definition or host binding exists.
        :raises Exception: If definition evaluation fails.

        .. note::
           Local module definitions shadow host bindings with the same name.
        """
        return await resolve_name(self, name, span=span)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def get_resolved(self, name: str, span: SourceSpan | None) -> object:
        """Resolve one validated name while retaining its diagnostic span.

        :param name: Non-empty variable name.
        :param span: Optional requesting source range.
        :returns: Cached, host-provided, or newly evaluated value.
        :raises LclNameError: If hierarchy lookup cannot select the name.
        :raises Exception: If the selected definition evaluation fails.

        .. note::
           Waiters shield a shared owner Task from caller cancellation.
        """
        return await get_resolved(self, name, span)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    async def evaluate_definition(self, name: str) -> object:
        """Evaluate and atomically publish one owned definition snapshot.

        :param name: Definition name owned by this Frame.
        :returns: Newly evaluated value after cache and trace publication.
        :raises Exception: If evaluation fails after publishing its failure.

        .. note::
           Flight cleanup occurs even for cancellation or base exceptions.
        """
        return await evaluate_definition(self, name)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    def mixin(self, values: dict[str, object]) -> None:
        """Copy host bindings into an open Frame.

        :param values: String-keyed host bindings applied right-biased.
        :returns: ``None`` after the atomic mapping update.
        :raises LclValidationError: If *values* is not a string-keyed dictionary.
        :raises LclValidationError: If a host-binding name is empty.
        :raises LclClosedFrameError: If Frame closing has begun.

        .. note::
           Validation and detachment finish before any owned state is changed.
        """
        update_host_bindings(self, values)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    def inspect_variable(self, var_name: str) -> VariableInspectionTree:
        """Inspect one selected variable and its unique direct dependency names.

        :param var_name: Non-empty name whose lookup starts at this Frame.
        :returns: A detached tree of cache, syntax, path, and dependency evidence.
        :raises LclValidationError: If *var_name* is not a string.
        :raises LclValidationError: If *var_name* is empty or the parent graph cycles.
        :raises LclClosedFrameError: If this Frame is closing or closed.

        .. note::
           Inspection never evaluates, awaits, creates tasks, or publishes traces.
        """
        return inspect_variable(self, var_name)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E31_FRAME_CONSTRUCTION_NATIVE_FAILURE)
    def dependency_snapshot(self, name: str) -> DependencySnapshot:
        """Return point-in-time dependency evidence for one owned definition.

        :param name: Non-empty definition name to inspect.
        :returns: Immutable static, dynamic, and reconciled edge evidence.
        :raises LclValidationError: If *name* is empty.
        :raises LclEvaluationError: If *name* selects a host binding.
        :raises LclNameError: If *name* is absent from the Frame hierarchy.
        :raises LclClosedFrameError: If this Frame is closing or closed.

        .. note::
           Parent definitions are inspected in their owning parent Frame.
        """
        return get_dependency_snapshot(self, name)

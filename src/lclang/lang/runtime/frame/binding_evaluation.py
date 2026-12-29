# Shared implementation modules intentionally access owner state.
# pyright: reportPrivateUsage=false

"""Lazy Frame lookup, evaluation, and cache publication.

Defines ``get_value``, ``evaluate_expression``, ``resolve_name``, ``get_resolved``,
``read_selected_binding``, ``read_binding_result``, ``evaluate_definition``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from lclang.error import LclEvaluationError, RuntimeErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.native_wrap import is_ordinary_failure
from lclang.error.operation_guard import guard_async_failure

if TYPE_CHECKING:
    from lclang.lang.runtime.frame.frame import Frame

import inspect
from typing import Any, cast

from lclang.error import LclNameError
from lclang.error.awaitable_failure import resolve_operation_value
from lclang.error.verbose_context import is_verbose_enabled, scope_verbose_request
from lclang.error.verbose_diagnostic import (
    internal_masked_scope,
)
from lclang.error.verbose_guard import ignore_verbose_failure
from lclang.lang.common.identifiers import VarName
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.evaluator.ast_interpreter import interpret_expression
from lclang.lang.engine.evaluator.definition_scope import definition_scope
from lclang.lang.engine.evaluator.display_capture import (
    ACTIVE_DISPLAY_CAPTURE,
)
from lclang.lang.engine.evaluator.display_requests import scope_display_request
from lclang.lang.engine.evaluator.evaluation_journal import record_value_read
from lclang.lang.engine.evaluator.name_resolver import Resolver
from lclang.lang.engine.parser import parse_expression
from lclang.lang.runtime.frame.binding_lookup import (
    ACTIVE_HOST_INPUTS,
    BindingSelection,
    find_scoped_factory,
    is_borrowed_result,
    is_name_masked,
    select_binding,
)
from lclang.lang.runtime.frame.binding_masking import scope_binding_mask, scope_owner_observers
from lclang.lang.runtime.frame.binding_tracing import (
    describe_binding_execution,
    render_binding_payload,
    trace_binding_failure,
    trace_binding_value,
    trace_cached_failure_publication,
    trace_missing_binding,
)
from lclang.lang.runtime.frame.cache_lifecycle import CachedFailure, CachedValue
from lclang.lang.runtime.frame.evaluation_flight import wait_for_definition
from lclang.lang.runtime.frame.evaluation_limit import internal_budget_scope
from lclang.lang.runtime.frame.fallback_marker import NO_FALLBACK
from lclang.lang.runtime.frame.scoped_proxy import FrameProxy
from lclang.utils.binding_mask import MASKED_VALUE
from lclang.utils.task_wait import track_task_owner


@guard_async_failure(LclEvaluationError, RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE)
async def get_value(requester: Frame, name: str, fallback: object = NO_FALLBACK) -> object:
    """Select once for :meth:`Frame.get` and trace a fallback only on a miss.

    :param requester: Origin of the lookup and its diagnostic mask.
    :param name: Unvalidated public name.
    :param fallback: Opaque payload or the no-fallback marker.
    :returns: Selected result or untouched fallback.
    :raises LclValidationError: If *name* is empty.
    :raises LclNameError: If a required binding is missing.
    :raises Exception: If the selected binding fails.
    """
    frame = requester
    frame._cache.ensure_open(None)
    if not name:
        raise LclValidationError(
            "variable name cannot be empty", code=RuntimeErrorCode.E33_VARIABLE_NAME_CANNOT_BE_EMPTY
        )
    selected = select_binding(requester, name)
    if selected.owner is None:
        if fallback is NO_FALLBACK:
            return await read_selected_binding(requester, name, None, selected)
        trace_binding_value(frame, name, "fallback", fallback)
        return fallback
    return await read_selected_binding(requester, name, None, selected)


@guard_async_failure(LclEvaluationError, RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE)
async def evaluate_expression(requester: Frame, expr: str) -> object:
    """Parse the root for :meth:`Frame.evaluate` outside the definition cache.

    :param requester: Resolver that supplies named dependencies and limits.
    :param expr: Full expression text.
    :returns: Result from the temporary expression scope.
    :raises LclValidationError: If *expr* is not a string.
    :raises LclClosedFrameError: If closing has begun.
    """
    frame = requester
    frame._cache.ensure_open(None)
    if not isinstance(expr, str):
        raise LclValidationError(
            "Frame expression must be a string",
            code=RuntimeErrorCode.E33_FRAME_EXPRESSION_MUST_BE_A_STRING,
        )
    node = parse_expression(expr)
    with definition_scope("<expr>"), internal_budget_scope(frame.limits):
        return await interpret_expression(node, cast(Resolver, requester))


@guard_async_failure(LclEvaluationError, RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE)
async def resolve_name(requester: Frame, name: VarName, *, span: SourceSpan) -> object:
    """Record a semantic read only after the resolver returns successfully.

    :param requester: Frame supplying the effective mask.
    :param name: Identifier from the name node.
    :param span: Location of the reference in the requesting expression.
    :returns: Value consumed by the interpreter.
    :raises LclNameError: If lookup fails.
    :raises Exception: If evaluation fails.
    """
    frame = requester
    frame._cache.ensure_open(span)
    result = await requester.get_resolved(str(name), span)
    record_value_read(str(name), result, span, masked=is_name_masked(requester, str(name)))
    return result


@guard_async_failure(LclEvaluationError, RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE)
async def get_resolved(requester: Frame, name: str, span: SourceSpan | None) -> object:
    """Carry the source location through selection and the shielded wait.

    :param requester: Starting scope for the interpreter.
    :param name: Already validated name.
    :param span: Request site, if known.
    :returns: Value from the selected owner.
    :raises LclNameError: If selection has no owner.
    :raises Exception: If the binding fails.
    """
    frame = requester
    frame._cache.ensure_open(span)
    return await read_selected_binding(requester, name, span, select_binding(requester, name))


@guard_async_failure(LclEvaluationError, RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE)
async def read_selected_binding(
    requester: Frame,
    name: str,
    span: SourceSpan | None,
    selected: BindingSelection,
) -> object:
    """Read a selected binding without repeating hierarchy classification.

    :param requester: Concrete Frame providing the operation state.
    :param name: Normalized selected name.
    :param span: Optional requesting source range.
    :param selected: Selection made by this operation before any await.
    :returns: Proxy, host value or committed definition result.
    :raises LclNameError: If selection has no owner.
    :raises Exception: If evaluation or lifecycle validation fails.
    """
    owner = selected.owner
    execution = describe_binding_execution(selected, name)
    display_enabled = is_verbose_enabled() or ACTIVE_DISPLAY_CAPTURE.get() is not None
    node = selected.get_definition(name) if display_enabled else None
    masked = is_name_masked(requester, name)
    with (
        scope_verbose_request(
            name,
            str(requester.frame_id),
            None if owner is None else str(owner.frame_id),
            tuple(str(item) for item in selected.path),
            execution,
        ),
        scope_display_request(name, node, execution, masked=masked) as display,
        scope_binding_mask(masked),
    ):
        result = await read_binding_result(requester, name, span, selected)
        with ignore_verbose_failure(required=ACTIVE_DISPLAY_CAPTURE.get() is not None):
            if display is not None:
                display.result = (
                    MASKED_VALUE
                    if display.masked
                    else render_binding_payload(owner or requester, name, result)
                )
                if node is None or execution != "new evaluation":
                    source = {
                        "cached value": "cached",
                        "shared evaluation": "shared",
                        "native input": "native",
                        "external input": "external",
                    }.get(execution, "unknown")
                    display.label = f"{name}: {display.result} ({source})"
    if span is not None:
        source = {
            "new evaluation": "evaluated",
            "shared evaluation": "shared",
            "cached value": "cached",
            "native input": "native",
            "external input": "external",
        }.get(execution, "unknown")
        record_value_read(name, result, span, masked=masked, source=source)
    return result


async def read_binding_result(
    requester: Frame,
    name: str,
    span: SourceSpan | None,
    selected: BindingSelection,
) -> object:
    """Read the selection while the request context remains active.

    :param requester: Concrete Frame requesting the selected binding.
    :param name: Actual normalized binding name.
    :param span: Optional requesting source location.
    :param selected: Selection already obtained by ordinary hierarchy lookup.
    :returns: Existing proxy, host value, cached result or shared evaluation result.
    :raises LclNameError: If selection has no owner.
    :raises Exception: If the existing evaluation fails.
    """
    frame = requester
    frame._cache.ensure_open(span)
    owner = selected.owner
    if owner is None:
        trace_missing_binding(frame, name)
        error = LclNameError(
            f"unknown variable: {name}", span=span, code=RuntimeErrorCode.E33_UNKNOWN_VARIABLE
        )
        trace_binding_failure(error, name, frame=frame)
        raise error
    binding_kind = selected.kind
    if binding_kind == "proxy":
        return FrameProxy(requester, tuple(name.split(".")))
    if binding_kind == "factory":
        factory = find_scoped_factory(owner, name)
        from lclang.lang.runtime.frame.environment_proxy import BoundEnvironment
        from lclang.utils.process_environment import Environment

        if isinstance(factory, Environment):
            return BoundEnvironment(requester, tuple(name.split(".")), factory)
        return cast(Any, factory).bind(requester, tuple(name.split(".")))
    frame = owner
    frame._cache.ensure_open(span)
    if selected.get_definition(name) is not None:
        entry = frame._cache.lookup(name)
        if isinstance(entry, CachedValue):
            trace_binding_value(frame, name, "cached", entry.value)
            return entry.value
        if isinstance(entry, CachedFailure):
            trace_binding_failure(entry.error, name, frame=frame, cached=True)
            raise entry.error.with_traceback(entry.traceback)
        task = frame._cache.tasks.find_task(name)
        source = "shared-lcl-evaluation" if task is not None else "lcl-evaluated"
        if task is None:
            with scope_owner_observers(owner, name):
                task = frame._cache.tasks.start_task(name, owner.evaluate_definition, refresh=False)
        try:
            result = await wait_for_definition(task, name, span)
        except BaseException as error:
            trace_binding_failure(error, name, frame=frame)
            raise
        trace_binding_value(frame, name, source, result)
        return result
    source = "native-provided" if frame.native_values else "external-provided"
    value = frame.values[name]
    if (inputs := ACTIVE_HOST_INPUTS.get()) is not None:
        inputs[id(value)] = value
    try:
        result = await resolve_operation_value(
            value,
            LclEvaluationError,
            RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE,
        )
    except BaseException as error:
        trace_binding_failure(
            error,
            name,
            frame=frame,
            phase=(
                "awaiting external input"
                if inspect.isawaitable(value)
                else "reading external input"
            ),
        )
        raise
    trace_binding_value(frame, name, source, result)
    return result


@guard_async_failure(LclEvaluationError, RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE)
async def evaluate_definition(requester: Frame, name: str) -> object:
    """Publish a local value or ordinary failure with its dependency trace.

    :param requester: Owning Frame chosen before creating the task.
    :param name: Key in that owner's definition mapping.
    :returns: Published value after releasing temporary host references.
    :raises Exception: If interpretation fails. Cancellation leaves the prior
        publication intact. The task registry removes the owner on exit.
    """
    frame = requester
    inputs: dict[int, object] = {}
    try:
        evidence, resolver = frame._dependencies.stage(name, cast(Resolver, requester))
        try:
            with (
                track_task_owner(name),
                ACTIVE_HOST_INPUTS.set(inputs),
                definition_scope(name),
                internal_budget_scope(frame.limits),
                internal_masked_scope(is_name_masked(frame, name)),
            ):
                result = await interpret_expression(frame.module.definitions[name], resolver)
        except Exception as error:
            if not is_ordinary_failure(error):
                raise
            frame._cache.commit_failure(name, error, evidence)
            trace_cached_failure_publication(name, error, owner=str(frame.frame_id))
            raise
        borrowed = id(result) in inputs or is_borrowed_result(frame, result)
        frame._cache.commit_result(name, result, evidence, borrowed=borrowed)
        return result
    finally:
        inputs.clear()

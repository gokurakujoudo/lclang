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
from lclang.error.operation_guard import guard_async_failure

if TYPE_CHECKING:
    from lclang.lang.runtime.frame.frame import Frame

import asyncio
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
    BindingSelection,
    find_scoped_factory,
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
from lclang.lang.runtime.frame.evaluation_flight import (
    internal_check_cycle,
    internal_enter_flight,
    internal_leave_flight,
)
from lclang.lang.runtime.frame.evaluation_limit import internal_budget_scope
from lclang.lang.runtime.frame.fallback_marker import NO_FALLBACK
from lclang.lang.runtime.frame.scoped_proxy import FrameProxy
from lclang.utils.binding_mask import MASKED_VALUE


@guard_async_failure(LclEvaluationError, RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE)
async def get_value(requester: Frame, name: str, fallback: object = NO_FALLBACK) -> object:
    """Resolve one local definition or host binding.

    :param requester: Concrete Frame providing the operation state.
    :param name: Non-empty variable name to resolve.
    :param fallback: Value returned unchanged when *name* is absent.
    :returns: Cached or newly evaluated value, or the explicit fallback.
    :raises LclValidationError: If *name* is empty.
    :raises LclNameError: If no binding exists and fallback is ``NO_FALLBACK``.
    :raises Exception: If definition evaluation fails.

    .. note::
       Successful values and ordinary failure instances are cached by name.
       A fallback is neither resolved nor cached and never replaces a
       failure from an existing definition.
    """
    frame = requester
    frame._lifecycle.ensure_open(None)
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
    """Evaluate one unnamed expression against this open Frame.

    :param requester: Concrete Frame providing the operation state.
    :param expr: Complete LCL source expression.
    :returns: Fully resolved uncached result.
    :raises LclValidationError: If *expr* is not a string.
    :raises LclClosedFrameError: If Frame closing has begun.

    .. note::
       Named dependencies retain ordinary Frame caching while the root
       expression uses ``<expr>`` as its lexical ``lhs()`` owner.
    """
    frame = requester
    frame._lifecycle.ensure_open(None)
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
    """Resolve a name for the language evaluator.

    :param requester: Concrete Frame providing the operation state.
    :param name: Variable requested by a semantic name node.
    :param span: Requesting source range for missing-name diagnostics.
    :returns: Cached or newly evaluated value.
    :raises LclNameError: If no definition or host binding exists.
    :raises Exception: If definition evaluation fails.

    .. note::
       Local module definitions shadow host bindings with the same name.
    """
    frame = requester
    frame._lifecycle.ensure_open(span)
    result = await requester.get_resolved(str(name), span)
    record_value_read(str(name), result, span, masked=is_name_masked(requester, str(name)))
    return result


@guard_async_failure(LclEvaluationError, RuntimeErrorCode.E33_BINDING_EVALUATION_NATIVE_FAILURE)
async def get_resolved(requester: Frame, name: str, span: SourceSpan | None) -> object:
    """Resolve one validated name while retaining its diagnostic span.

    :param requester: Concrete Frame providing the operation state.
    :param name: Non-empty variable name.
    :param span: Optional requesting source range.
    :returns: Cached, host-provided, or newly evaluated value.
    :raises LclNameError: If hierarchy lookup cannot select the name.
    :raises Exception: If the selected definition evaluation fails.

    .. note::
       Waiters shield a shared owner Task from caller cancellation.
    """
    frame = requester
    frame._lifecycle.ensure_open(span)
    internal_check_cycle(requester, name, span)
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
    execution = describe_binding_execution(owner, name, selected.kind)
    display_enabled = is_verbose_enabled() or ACTIVE_DISPLAY_CAPTURE.get() is not None
    node = (
        owner.module.definitions.get(name)
        if display_enabled and owner is not None and selected.kind != "host"
        else None
    )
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
    frame._lifecycle.ensure_open(span)
    internal_check_cycle(requester, name, span)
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
    frame._lifecycle.ensure_open(span)
    internal_check_cycle(owner, name, span)
    if selected.kind != "host" and name in frame._results:
        result = frame._results[name]
        trace_binding_value(frame, name, "cached", result)
        return result
    if selected.kind != "host" and name in frame._failures:
        trace_binding_failure(frame._failures[name], name, frame=frame, cached=True)
        raise frame._failures[name]
    if selected.kind != "host" and name in frame.module.definitions:
        task = frame._inflight.get(name)
        source = "shared-lcl-evaluation" if task is not None else "lcl-evaluated"
        if task is None:
            with scope_owner_observers(owner, name):
                task = asyncio.create_task(owner.evaluate_definition(name))
            frame._inflight[name] = task
        try:
            result = await asyncio.shield(task)
        except BaseException as error:
            trace_binding_failure(error, name, frame=frame)
            raise
        trace_binding_value(frame, name, source, result)
        return result
    source = "native-provided" if frame.native_values else "external-provided"
    value = frame.values[name]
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
    """Evaluate and atomically publish one owned definition snapshot.

    :param requester: Concrete Frame providing the operation state.
    :param name: Definition name owned by this Frame.
    :returns: Newly evaluated value after cache and trace publication.
    :raises Exception: If evaluation fails after publishing its failure.

    .. note::
       Flight cleanup occurs even for cancellation or base exceptions.
    """
    frame = requester
    token = internal_enter_flight(requester, name)
    trace, resolver = frame._dependencies.stage(name, cast(Resolver, requester))
    try:
        try:
            with (
                definition_scope(name),
                internal_budget_scope(frame.limits),
                internal_masked_scope(is_name_masked(frame, name)),
            ):
                result = await interpret_expression(frame.module.definitions[name], resolver)
        except Exception as error:
            frame._lifecycle.commit_failure(name, error)
            trace_cached_failure_publication(name, error, owner=str(frame.frame_id))
            frame._dependencies.publish(name, trace)
            raise
        frame._lifecycle.commit_result(name, result)
        frame._dependencies.publish(name, trace)
        return result
    finally:
        internal_leave_flight(token)
        frame._inflight.pop(name, None)

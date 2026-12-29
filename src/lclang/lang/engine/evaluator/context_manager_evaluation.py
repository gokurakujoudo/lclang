"""Synchronous and asynchronous context-manager evaluation.

Defines ``internal_evaluate_with``, ``internal_enter_item``,
``internal_acquire``.
"""

from __future__ import annotations

from collections.abc import Callable
from types import TracebackType
from typing import cast

from lclang.error import LanguageErrorCode, LclError, LclEvaluationError
from lclang.error.failure_aggregation import combine_failures
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.lang.ast import LclWith
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.evaluator.evaluation_callback import EvaluateNode
from lclang.lang.engine.evaluator.name_resolver import Resolver, ScopedResolver
from lclang.utils.awaitable_resolution import resolve_awaitable

type ExitMethod = Callable[
    [type[BaseException] | None, BaseException | None, TracebackType | None],
    object,
]


async def internal_evaluate_with(
    node: LclWith,
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> object:
    """Evaluate every context item and then the protected body.

    :param node: ``with`` AST node containing context items and body.
    :param resolver: Resolver providing the surrounding lexical scope.
    :param evaluate: Recursive evaluator for contexts and the body.
    :returns: Result produced by the protected body, or ``None`` when an exit
       method suppresses an exception.

    .. note::
       Nested acquisition is unwound in reverse order so each manager exits
       after all managers acquired inside it.
    """
    return await internal_enter_item(node, 0, resolver, evaluate)


async def internal_enter_item(
    node: LclWith,
    index: int,
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> object:
    """Acquire one context item and recursively evaluate the remaining items.

    :param node: ``with`` AST node being traversed.
    :param index: Zero-based item position to acquire next.
    :param resolver: Resolver for the current lexical scope.
    :param evaluate: Recursive evaluator for context expressions and the body.
    :returns: Protected-body result, or ``None`` if an exit suppresses failure.

    .. note::
       Bound targets use a layered resolver, and every acquired manager gets an
       exit call even when a nested body or acquisition raises.
    """
    if index == len(node.items):
        return await evaluate(node.body, resolver)
    item = node.items[index]
    manager = await evaluate(item.context, resolver)
    try:
        value, exit_method = await internal_acquire(manager, item.span)
    except LclError:
        raise
    except Exception as error:
        raise wrap_failure(
            error, LclEvaluationError, LanguageErrorCode.E38_CONTEXT_ENTER_FAILURE, span=item.span
        ) from error
    scope = resolver
    if item.target is not None:
        scope = ScopedResolver({str(item.target): value}, resolver)
    try:
        result = await internal_enter_item(node, index + 1, scope, evaluate)
    except BaseException as error:
        try:
            suppressed = await resolve_awaitable(
                exit_method(type(error), error, error.__traceback__)
            )
            if suppressed:
                return None
        except BaseException as cleanup:
            failure = (
                wrap_failure(
                    cleanup,
                    LclEvaluationError,
                    LanguageErrorCode.E38_CONTEXT_EXIT_FAILURE,
                    span=item.span,
                )
                if is_ordinary_failure(cleanup)
                else cleanup
            )
            combined = combine_failures(
                error, failure, code=LanguageErrorCode.E38_COMPOSITE_FAILURE
            )
            raise combined from combined.__cause__
        raise
    try:
        await resolve_awaitable(exit_method(None, None, None))
    except LclError:
        raise
    except Exception as error:
        raise wrap_failure(
            error, LclEvaluationError, LanguageErrorCode.E38_CONTEXT_EXIT_FAILURE, span=item.span
        ) from error
    return result


async def internal_acquire(manager: object, span: SourceSpan) -> tuple[object, ExitMethod]:
    """Acquire a synchronous or asynchronous context manager.

    :param manager: Evaluated context-manager candidate.
    :param span: Source range of the manager expression.
    :returns: Entered context value and its compatible exit callback.
    :raises LclEvaluationError: If neither protocol has two callable methods.

    .. note::
       Asynchronous ``__aenter__``/``__aexit__`` takes precedence when both
       protocols are present; all callback results are resolved as awaitables.
    """
    enter = getattr(manager, "__aenter__", None)
    leave = getattr(manager, "__aexit__", None)
    if not (callable(enter) and callable(leave)):
        enter = getattr(manager, "__enter__", None)
        leave = getattr(manager, "__exit__", None)
    if not callable(enter) or not callable(leave):
        raise LclEvaluationError(
            "context manager requires callable enter and exit methods",
            code=LanguageErrorCode.E38_CONTEXT_ENTER_FAILURE,
            span=span,
        )
    return await resolve_awaitable(enter()), cast(ExitMethod, leave)

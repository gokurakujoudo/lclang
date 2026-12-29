"""Uniform asynchronous iteration over sync and async application values.

Defines ``iterate_values`` and ``manage_iteration``.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterable, Generator, Iterable
from contextlib import asynccontextmanager
from typing import cast

from lclang.error import LanguageErrorCode, LclError, LclEvaluationError
from lclang.error.failure_aggregation import combine_failures
from lclang.error.native_wrap import wrap_failure
from lclang.utils.awaitable_resolution import resolve_awaitable


@asynccontextmanager
async def manage_iteration[T](
    iterator: T, *, borrowed_from: object | None = None
) -> AsyncGenerator[T]:
    """Close an owned generator when its consumer stops, including on cancellation.

    :param iterator: Stream used by the consumer.
    :param borrowed_from: Leave the stream open when it is the original input itself.
    :returns: A context that yields the same stream without restarting it.
    :raises BaseException: If iteration or cleanup fails. Preserve both failures
       when the consumer and the generator fail together.
    """
    pending: BaseException | None = None
    try:
        yield iterator
    except BaseException as error:
        if not isinstance(error, GeneratorExit):
            pending = error
        raise
    finally:
        if iterator is not borrowed_from:
            try:
                if isinstance(iterator, AsyncGenerator):
                    await iterator.aclose()
                elif isinstance(iterator, Generator):
                    iterator.close()
            except BaseException as cleanup:
                if pending is None:
                    raise
                combined = combine_failures(pending, cleanup)
                raise combined from combined.__cause__


async def iterate_values(value: object, *, owned: bool = False) -> AsyncGenerator[object]:
    """Yield values from an asynchronous or synchronous iterable.

    :param value: Object providing ``__aiter__`` or ``__iter__``.
    :param owned: Close a generator expression created for this expansion.
    :returns: Async iterator preserving the input's iteration order.
    :raises LclEvaluationError: If iteration is unavailable or fails.

    .. note::
       Async iteration is preferred when an object implements both protocols.
       Every yielded item is recursively resolved before reaching its consumer.
    """
    borrowed = None if owned else value
    if not isinstance(value, (AsyncIterable, Iterable)):
        raise LclEvaluationError("value is not iterable", code=LanguageErrorCode.E35_NOT_ITERABLE)
    try:
        if isinstance(value, AsyncIterable):
            stream = aiter(cast(AsyncIterable[object], value))
            async with manage_iteration(stream, borrowed_from=borrowed):
                while True:
                    try:
                        item = await anext(stream)
                    except StopAsyncIteration:
                        return
                    yield await resolve_awaitable(item)
        else:
            items = iter(cast(Iterable[object], value))
            async with manage_iteration(items, borrowed_from=borrowed):
                while True:
                    try:
                        item = next(items)
                    except StopIteration:
                        return
                    yield await resolve_awaitable(item)
    except LclError:
        raise
    except Exception as error:
        raise wrap_failure(
            error, LclEvaluationError, LanguageErrorCode.E35_ITERATION_FAILURE
        ) from error

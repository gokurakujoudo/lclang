"""Function re-entry follows task identity across inherited contexts."""

import asyncio
import gc
from collections.abc import Awaitable, Callable
from weakref import ref

import pytest

from lclang.error import LclEvaluationError
from lclang.lang.engine.evaluator.ast_interpreter import interpret_expression
from lclang.lang.engine.evaluator.lcl_function import LclFunctionValue
from lclang.lang.engine.parser import parse_expression


async def create_function(callback: Callable[[int], Awaitable[object]]) -> LclFunctionValue:
    """Create a single LCL closure whose body delegates to a host callback."""
    function = await interpret_expression(
        parse_expression("value -> callback(value)"), {"callback": callback}
    )
    assert isinstance(function, LclFunctionValue)
    return function


@pytest.mark.asyncio
async def test_child_and_sibling_calls_can_overlap_the_parent() -> None:
    """A running parent can wait for two independent calls to the same closure."""
    function: LclFunctionValue

    async def callback(value: int) -> object:
        if value:
            await asyncio.sleep(0)
            return value
        return await asyncio.gather(function(1), function(2))

    function = await create_function(callback)
    assert await function(0) == [1, 2]


@pytest.mark.asyncio
async def test_delayed_child_does_not_retain_or_reenter_a_completed_parent() -> None:
    """An inherited context must allow the parent task to be collected before reuse."""
    function: LclFunctionValue
    release = asyncio.Event()
    children: list[asyncio.Task[object]] = []

    async def later() -> object:
        await release.wait()
        return await function(1)

    async def callback(value: int) -> object:
        if not value:
            children.append(asyncio.create_task(later()))
        return value

    function = await create_function(callback)
    parent = asyncio.create_task(function(0))
    assert await parent == 0
    reference = ref(parent)
    del parent
    await asyncio.sleep(0)
    gc.collect()
    collected = reference() is None
    release.set()
    assert await children[0] == 1
    assert collected


@pytest.mark.asyncio
async def test_retaining_a_function_failure_does_not_keep_its_task_alive() -> None:
    """A caller can retain the diagnostic and traceback after the task is gone."""

    async def fail(value: int) -> int:
        raise ValueError(value)

    function = await create_function(fail)
    caller = asyncio.create_task(function(1))
    reference = ref(caller)
    with pytest.raises(LclEvaluationError) as caught:
        await caller
    del caller
    await asyncio.sleep(0)
    gc.collect()
    assert caught.value.__traceback__ is not None
    assert reference() is None


@pytest.mark.asyncio
async def test_cancelled_call_can_retry_in_the_same_task() -> None:
    """The recursion guard is removed before the caller handles cancellation."""
    started = asyncio.Event()

    async def callback(value: int) -> int:
        if not value:
            started.set()
            await asyncio.Event().wait()
        return value

    function = await create_function(callback)

    async def retry() -> object:
        with pytest.raises(asyncio.CancelledError):
            await function(0)
        return await function(1)

    caller = asyncio.create_task(retry())
    await started.wait()
    caller.cancel()
    assert await caller == 1

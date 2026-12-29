"""Exercise the boundary between LCL callbacks and synchronous Python built-ins."""

import asyncio
from collections.abc import Iterator
from inspect import CORO_CLOSED, getcoroutinestate
from typing import cast

import pytest

from lclang.error import LclEvaluationError
from lclang.lang import define_frame, define_module


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source",
    [
        "iter.collect(filter(x -> x > 0, [-1, 2]))",
        "select(predicate, [])",
        "sorted([1], key=predicate)",
        "order([], key=predicate)",
        "min(2, 1, key=predicate)",
        "max([2], key=predicate)",
        "filter(host, [])",
    ],
)
async def test_known_async_callbacks_fail_before_iteration(source: str) -> None:
    """Reject an asynchronous callback even when the built-in would never invoke it."""

    async def host(value: int) -> bool:
        return value > 0

    module = define_module("callbacks", {"predicate": "x -> x > 0", "result": source})
    async with define_frame(
        module, preset={"select": filter, "order": sorted, "host": host}
    ) as frame:
        with pytest.raises(LclEvaluationError) as caught:
            await frame.get("result")
    assert caught.value.code == "LCL132197"
    assert "synchronous" in caught.value.message
    assert caught.value.span is not None


@pytest.mark.asyncio
async def test_synchronous_callbacks_remain_lazy_and_map_items_are_awaited() -> None:
    """Only the real built-ins have special callback positions."""
    calls: list[int] = []

    def positive(value: int) -> bool:
        calls.append(value)
        return value > 0

    async with define_frame(preset={"positive": positive, "magnitude": abs}) as frame:
        items = cast(Iterator[int], await frame.evaluate("filter(positive, [-1, 2, 3])"))
        assert calls == []
        assert next(items) == 2
        assert calls == [-1, 2]
        assert await frame.evaluate("[*filter(None, [0, 2])]") == [2]
        assert await frame.evaluate("sorted([-3, 2], key=magnitude)") == [2, -3]
        assert await frame.evaluate("max([-3, 2], key=None)") == 2
        assert await frame.evaluate("min([-3, 2])") == -3
        assert await frame.evaluate("[x for x in [-1, 2] if x > 0]") == [2]
        assert await frame.evaluate("[*map(x -> x + 1, [1, 2])]") == [2, 3]
        assert await frame.evaluate("iter.collect(map(x -> x + 1, [1, 2]))") == [2, 3]

    def application_filter(callback: object, values: list[int]) -> list[int]:
        return values

    async with define_frame(preset={"filter": application_filter}) as frame:
        assert await frame.evaluate("filter(x -> x, [0])") == [0]


@pytest.mark.asyncio
async def test_unexpected_awaitable_is_rejected_when_used() -> None:
    """Close a fresh coroutine without cancelling a future kept by its host."""

    async def predicate(value: int) -> bool:
        return value > 0

    pending = predicate(2)
    future = asyncio.get_running_loop().create_future()

    def dynamic(value: int) -> object:
        return pending if value == 2 else future

    try:
        async with define_frame(preset={"dynamic": dynamic}) as frame:
            items = cast(Iterator[int], await frame.evaluate("filter(dynamic, [2])"))
            with pytest.raises(LclEvaluationError) as lazy:
                next(items)
            assert lazy.value.code == "LCL132197"
            assert getcoroutinestate(pending) == CORO_CLOSED
            with pytest.raises(LclEvaluationError) as eager:
                await frame.evaluate("sorted([3], key=dynamic)")
            assert eager.value.code == "LCL132197"
            assert not future.done()
    finally:
        pending.close()
        future.cancel()


@pytest.mark.asyncio
async def test_host_retains_a_coroutine_already_in_progress() -> None:
    """A running task must be free to resume after the callback returns its coroutine."""
    started = asyncio.Event()
    finish = asyncio.Event()

    async def work() -> int:
        started.set()
        await finish.wait()
        return 42

    pending = work()
    task = asyncio.create_task(pending)
    await started.wait()

    def key(value: int) -> object:
        assert value == 1
        return pending

    try:
        async with define_frame(preset={"key": key}) as frame:
            with pytest.raises(LclEvaluationError, match="synchronous"):
                await frame.evaluate("sorted([1], key=key)")
    finally:
        finish.set()
        assert await task == 42

"""Dependency cycles between independently scheduled Frame owners."""

import asyncio

import pytest

from lclang.error import LclCircularDependencyError, LclEvaluationError, RuntimeErrorCode
from lclang.lang import Frame, define_module
from tests.support.concurrency import CountingGate
from tests.support.concurrency import task_factory as task_factory

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("task_factory")]


async def test_separate_owners_detect_a_three_task_cycle() -> None:
    """Every owner starts before its first dependency lookup."""
    ready = asyncio.Barrier(3)

    async def start() -> int:
        await ready.wait()
        return 0

    module = define_module("ring", {"a": "start() + b", "b": "start() + c", "c": "start() + a"})
    async with Frame(module, values={"start": start}) as frame:
        async with asyncio.timeout(2):
            errors = await asyncio.gather(
                *(frame.get(name) for name in ("a", "b", "c")), return_exceptions=True
            )
        error = errors[0]
        assert isinstance(error, LclCircularDependencyError)
        assert all(item is error for item in errors)
        assert error.code == RuntimeErrorCode.E33_CHECK_CYCLE_FAILURE
        assert error.span is not None
        assert error.message in {
            "circular dependency: a -> b -> c -> a",
            "circular dependency: b -> c -> a -> b",
            "circular dependency: c -> a -> b -> c",
        }


@pytest.mark.parametrize("refresh", [False, True])
async def test_refresh_cannot_wait_on_itself_through_another_owner(refresh: bool) -> None:
    """A refresh can find either an initial evaluation or another pending refresh."""
    ready = asyncio.Barrier(2)
    recovering = False

    async def request(name: str) -> object:
        if recovering:
            return 42
        await ready.wait()
        return await frame.recalculate(name)

    module = define_module("ring", {"a": "request('b')", "b": "request('a')"})
    async with Frame(module, values={"request": request}) as frame:
        read = frame.recalculate if refresh else frame.get
        async with asyncio.timeout(2):
            errors = await asyncio.gather(read("a"), read("b"), return_exceptions=True)
        for error in errors:
            assert isinstance(error, LclCircularDependencyError)
            assert error.message in {
                "circular dependency: a -> b -> a",
                "circular dependency: b -> a -> b",
            }
        recovering = True
        assert await frame.recalculate("a") == 42
        assert await frame.recalculate("b") == 42


async def test_completion_retires_each_refresh_before_the_next_one() -> None:
    """Sequential refresh calls always evaluate again."""
    calls = 0

    def read() -> int:
        nonlocal calls
        calls += 1
        return calls

    async with Frame(define_module("counter", {"n": "read()"}), values={"read": read}) as frame:
        counts = [await frame.get("n")]
        counts.extend([await frame.recalculate("n") for _ in range(3)])
        assert counts == [1, 2, 3, 4]


async def test_refresh_failure_and_cancellation_allow_another_attempt() -> None:
    """Failure replaces the snapshot. Cancellation preserves it."""
    calls = 0

    def read() -> int:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("failed refresh")
        if calls == 3:
            raise asyncio.CancelledError
        return calls

    async with Frame(define_module("retry", {"n": "read()"}), values={"read": read}) as frame:
        assert await frame.get("n") == 1
        with pytest.raises(LclEvaluationError, match="failed refresh") as failed:
            await frame.recalculate("n")
        with pytest.raises(asyncio.CancelledError):
            await frame.recalculate("n")
        with pytest.raises(LclEvaluationError) as cached:
            await frame.get("n")
        assert cached.value is failed.value
        assert await frame.recalculate("n") == 4


@pytest.mark.parametrize("grouped", [False, True])
async def test_refresh_waiting_for_a_read_propagates_iterator_termination(grouped: bool) -> None:
    """A control signal ends both waits without publishing a failure or retrying."""
    gate = CountingGate(42)
    signal = StopAsyncIteration()
    error = ExceptionGroup("stop", [signal, ValueError()]) if grouped else signal

    async def read() -> object:
        result = await gate.run()
        if gate.calls == 1:
            raise error
        return result

    async with Frame(define_module("stop", {"n": "read()"}), values={"read": read}) as frame:
        first = asyncio.create_task(frame.get("n"))
        await gate.started.wait()
        asyncio.get_running_loop().call_soon(gate.release.set)
        with pytest.raises(type(error)) as refresh:
            await frame.recalculate("n")
        with pytest.raises(type(error)) as initial:
            await first
        assert refresh.value is initial.value is error
        assert gate.calls == 1
        assert await frame.get("n") == 42
        assert gate.calls == 2


async def test_cancelled_refresh_waiter_leaves_other_waiter_and_old_snapshot_intact() -> None:
    """Only one owner runs, and readers keep the old value until it finishes."""
    gate = CountingGate(1, block_after=1)
    async with Frame(define_module("share", {"n": "read()"}), values={"read": gate.run}) as frame:
        assert await frame.get("n") == 1
        cancelled = asyncio.create_task(frame.recalculate("n"))
        await gate.started.wait()
        other = asyncio.create_task(frame.recalculate("n"))
        await asyncio.sleep(0)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert await frame.get("n") == 1
        gate.value = 2
        gate.release.set()
        assert await other == 2 and await frame.get("n") == 2
        assert gate.calls == 2


async def test_refresh_may_read_its_committed_snapshot() -> None:
    """Reading a completed value does not wait for the current owner."""
    started = False

    async def read() -> object:
        nonlocal started
        if started:
            return await frame.get("n")
        started = True
        return 42

    async with Frame(define_module("prior", {"n": "read()"}), values={"read": read}) as frame:
        assert await frame.get("n") == 42
        assert await frame.recalculate("n") == 42


async def test_callback_delegating_to_a_child_task_still_rejects_reentry() -> None:
    """A host callback may await a user-created task outside Frame's wait tracking."""

    async def read() -> object:
        return await asyncio.create_task(frame.get("n"))

    async with Frame(define_module("direct", {"n": "read()"}), values={"read": read}) as frame:
        async with asyncio.timeout(2):
            with pytest.raises(LclCircularDependencyError, match="n -> n"):
                await frame.get("n")

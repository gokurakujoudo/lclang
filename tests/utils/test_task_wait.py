"""Pending task waits end with the caller's scope."""

import asyncio

import pytest

from lclang.utils.task_wait import TASK_WAITS, track_task_owner, track_task_wait


@pytest.mark.asyncio
async def test_rejected_wait_can_be_inspected_without_registering_an_edge() -> None:
    """Direct and delegated callers can read the cycle and choose a fallback."""
    owner = asyncio.current_task()
    assert owner is not None

    async def inspect_cycle(task: asyncio.Task[object]) -> tuple[str, ...]:
        caller = asyncio.current_task()
        assert caller is not None
        with track_task_wait(task, "root") as cycle:
            assert caller not in TASK_WAITS
        assert caller not in TASK_WAITS
        return cycle

    with track_task_owner("root"):
        assert await inspect_cycle(owner) == ("root", "root")
        assert await asyncio.create_task(inspect_cycle(owner)) == ("root", "root")
    assert owner not in TASK_WAITS


@pytest.mark.asyncio
async def test_completed_task_has_no_wait_and_cancelled_waiter_leaves_no_edge() -> None:
    """Cancellation releases both task references without cancelling shared work."""
    release = asyncio.Event()
    started = asyncio.Event()
    owner = asyncio.create_task(release.wait())

    async def wait() -> None:
        with track_task_wait(owner, "work") as cycle:
            assert cycle == ()
            started.set()
            await asyncio.shield(owner)

    caller = asyncio.create_task(wait())
    await started.wait()
    assert TASK_WAITS[caller] == (owner, "work")
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert caller not in TASK_WAITS
    release.set()
    assert await owner
    with track_task_wait(owner, "work") as cycle:
        assert cycle == () and asyncio.current_task() not in TASK_WAITS

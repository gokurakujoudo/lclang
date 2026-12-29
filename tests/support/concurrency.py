"""Task scheduling and event-controlled probes for concurrent behavior tests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest
import pytest_asyncio


@pytest_asyncio.fixture(params=[False, True], ids=["default", "eager"])
async def task_factory(request: pytest.FixtureRequest) -> AsyncIterator[bool]:
    """Run a test with each standard asyncio task factory and restore the host factory."""
    loop = asyncio.get_running_loop()
    original = loop.get_task_factory()
    eager = bool(request.param)
    loop.set_task_factory(asyncio.eager_task_factory if eager else None)
    try:
        yield eager
    finally:
        loop.set_task_factory(original)


@dataclass(slots=True)
class CountingGate:
    """Count async calls and block selected owners behind an event.

    :param value: Result returned after release.
    :param block_after: Calls at or below this count return immediately.
    :param calls: Number of entered calls.
    :param started: Set when a blocked call reaches the gate.
    :param release: Allows blocked calls to finish.
    """

    value: object
    block_after: int = 0
    calls: int = 0
    started: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)

    async def run(self) -> object:
        """Enter the gate and return its current value.

        :returns: Current configured value after any required wait.
        """
        self.calls += 1
        if self.calls > self.block_after:
            self.started.set()
            await self.release.wait()
        return self.value


@dataclass(slots=True)
class AsyncCloseProbe:
    """Record and control asynchronous resource cleanup.

    :param close_calls: Number of close operations entered.
    :param close_started: Set when cleanup begins.
    :param release: Allows cleanup to finish.
    """

    close_calls: int = 0
    close_started: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)

    async def aclose(self) -> None:
        """Record one close and wait for explicit release."""
        self.close_calls += 1
        self.close_started.set()
        await self.release.wait()

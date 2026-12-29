"""Source work can outlive its last caller without leaking failures or capacity."""

import asyncio
from pathlib import Path

import pytest

from lclang.config import ConfigLoader, ConfigLoadLimits, ResolvedConfigSource
from lclang.config.config_source import canonical_config_path
from tests.config.support import MappingResolver


class PausedResolver(MappingResolver):
    """Let the test finish a read after all its original callers have left."""

    def __init__(self) -> None:
        """Start without any available sources."""
        super().__init__({})
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def resolve(
        self, path: Path, *, importer: ResolvedConfigSource | None
    ) -> ResolvedConfigSource:
        self.started.set()
        await self.release.wait()
        return await super().resolve(path, importer=importer)


@pytest.mark.asyncio
@pytest.mark.parametrize("next_name", ["first", "second"])
async def test_failed_read_releases_its_slot_before_completion_callbacks(next_name: str) -> None:
    """A retry or another path can use the only slot as soon as the owner fails."""
    first = canonical_config_path("first.lclcfg")
    target = canonical_config_path(f"{next_name}.lclcfg")
    resolver = PausedResolver()
    loader = ConfigLoader(resolver, ConfigLoadLimits(max_sources=1))
    waiter = asyncio.create_task(loader.load(first))
    await resolver.started.wait()
    owner = loader.tasks[first]
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert not owner.done()
    resolver.release.set()
    # Resume immediately after the read, ahead of the owner's done callbacks.
    await asyncio.sleep(0)
    assert owner.done() and not owner.cancelled()
    resolver.texts[target] = "value: 42\n"
    config = await loader.load(target)
    assert "value" in config.definitions
    assert resolver.calls[first] == (2 if first == target else 1)
    assert tuple(loader.tasks) == (target,)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "failure", "cancel"])
async def test_owner_settles_without_any_waiters(outcome: str) -> None:
    """The loader observes abandoned errors and retains only successful snapshots."""
    path = canonical_config_path("orphan.lclcfg")
    resolver = PausedResolver()
    loader = ConfigLoader(resolver)
    loop = asyncio.get_running_loop()
    reports: list[str] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _, context: reports.append(context["message"]))
    try:
        waiter = asyncio.create_task(loader.load(path))
        await resolver.started.wait()
        owner = loader.tasks[path]
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        if outcome == "success":
            resolver.texts[path] = "saved: 1\n"
        if outcome == "cancel":
            owner.cancel()
        resolver.release.set()
        await asyncio.wait((owner,))
        assert not reports
        if outcome == "success":
            resolver.texts.clear()
            assert "saved" in (await loader.load(path)).definitions
            assert resolver.calls[path] == 1
        else:
            assert owner.cancelled() == (outcome == "cancel")
            assert not loader.tasks
    finally:
        loop.set_exception_handler(previous)

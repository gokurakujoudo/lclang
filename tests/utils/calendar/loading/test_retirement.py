"""Calendar retirement across running loads and suspended dependency scans."""

import asyncio

import pytest

from lclang.utils.calendar import (
    BDCalendarManager,
    CalendarID,
    DayType,
    HardcodedBDCalendar,
    def_functional_calendar,
)
from tests.support.concurrency import task_factory as task_factory
from tests.utils.calendar.calendar_support import DictionaryLoader, GateLoader

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("task_factory")]


async def test_retirement_keeps_the_replacement_after_an_older_load_finishes() -> None:
    """Old callers finish with the original calendar while new callers see the replacement."""
    key = CalendarID("D")
    loader = GateLoader(asyncio.Event(), asyncio.Event())
    manager = BDCalendarManager((loader,))
    old = asyncio.create_task(manager.use_calendar(key))
    await loader.started.wait()
    cancelled = asyncio.create_task(manager.use_calendar(key))
    await asyncio.sleep(0)
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    replacement = HardcodedBDCalendar(key, {})
    assert await manager.retire_calendar(key, replacement) == set()
    assert await manager.use_calendar(key) is replacement
    loader.release.set()
    assert await old is not replacement
    assert manager.cached_calendars[key] is replacement
    assert await manager.use_calendar(key) is replacement
    assert loader.calls == 1


async def test_retirement_without_replacement_starts_a_fresh_load() -> None:
    """The old result can neither supply a later waiter nor remove its shared load."""
    key = CalendarID("D")
    loader = GateLoader(asyncio.Event(), asyncio.Event())
    manager = BDCalendarManager((loader,))
    old = asyncio.create_task(manager.use_calendar(key))
    await loader.started.wait()
    assert await manager.retire_calendar(key) == set()
    release_old = loader.release
    loader.started, loader.release = asyncio.Event(), asyncio.Event()
    fresh = asyncio.create_task(manager.use_calendar(key))
    release_old.set()
    original = await old
    assert key not in manager.cached_calendars
    await loader.started.wait()
    follower = asyncio.create_task(manager.use_calendar(key))
    await asyncio.sleep(0)
    loader.release.set()
    replacement = await fresh
    assert replacement is not original
    assert await follower is replacement
    assert manager.cached_calendars[key] is replacement
    assert loader.calls == 2


@pytest.mark.parametrize("replace_root", [False, True])
async def test_retirement_skips_newer_entries_after_dependency_inspection(
    replace_root: bool,
) -> None:
    """A second retirement can replace either the root or a dependant during a scan."""
    root, child = CalendarID("ROOT"), CalendarID("CHILD")
    started, release = asyncio.Event(), asyncio.Event()

    async def dependencies() -> set[CalendarID]:
        if not started.is_set():
            started.set()
            await release.wait()
        return {root}

    derived = def_functional_calendar(child, lambda _: DayType.Holiday, dependencies)
    base = HardcodedBDCalendar(root, {})
    manager = BDCalendarManager((DictionaryLoader({root: base, child: derived}),))
    await manager.use_calendar(root)
    await manager.use_calendar(child)
    stale = asyncio.create_task(manager.retire_calendar(root, base))
    await started.wait()
    key = root if replace_root else child
    replacement = HardcodedBDCalendar(key, {})
    removed = await manager.retire_calendar(key, replacement)
    assert removed == ({root, child} if replace_root else {child})
    release.set()
    assert await stale == (set() if replace_root else {root})
    assert manager.cached_calendars[key] is replacement


async def test_retirement_follows_indirect_dependencies_in_reverse_cache_order() -> None:
    """A grandchild cached before its parent still depends on the retired root."""
    root, child, leaf = CalendarID("ROOT"), CalendarID("CHILD"), CalendarID("LEAF")
    calendars = {
        leaf: def_functional_calendar(leaf, lambda _: DayType.Holiday, lambda: {child}),
        child: def_functional_calendar(child, lambda _: DayType.Holiday, lambda: {root}),
        root: HardcodedBDCalendar(root, {}),
    }
    manager = BDCalendarManager((DictionaryLoader(calendars),))
    for key in calendars:
        await manager.use_calendar(key)
    assert await manager.retire_calendar(root) == set(calendars)
    assert not manager.cached_calendars


async def test_retirement_detaches_a_dependant_refresh_and_preserves_unrelated_loads() -> None:
    """A running refresh cannot restore a dependant after its root has been retired."""
    root, child, other = CalendarID("ROOT"), CalendarID("CHILD"), CalendarID("OTHER")
    derived = def_functional_calendar(child, lambda _: DayType.Holiday, lambda: {root})
    calendars = {root: HardcodedBDCalendar(root, {}), child: derived}
    gate = GateLoader(asyncio.Event(), asyncio.Event())
    manager = BDCalendarManager((DictionaryLoader(calendars), gate))
    await manager.use_calendar(root)
    await manager.use_calendar(child)
    calendars.clear()
    refresh = asyncio.create_task(manager.load_named_calendar(child))
    await gate.started.wait()
    assert await manager.use_calendar(child) is derived
    independent = asyncio.create_task(manager.use_calendar(other))
    await asyncio.sleep(0)
    assert await manager.retire_calendar(root) == {root, child}
    gate.release.set()
    result = await refresh
    assert result is not None and result.calendar_id == child and result is not derived
    assert await independent is manager.cached_calendars[other]
    assert set(manager.cached_calendars) == {other}

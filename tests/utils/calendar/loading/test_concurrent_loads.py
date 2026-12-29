"""Exercise manager waits and retries under both standard task factories."""

import asyncio
from collections import Counter

import pytest

from lclang.error import CalendarCannotLoadException, UtilityErrorCode
from lclang.utils.calendar import (
    BDCalendar,
    BDCalendarLoader,
    BDCalendarManager,
    CalendarID,
    HardcodedBDCalendar,
)
from tests.support.concurrency import task_factory as task_factory
from tests.utils.calendar.calendar_support import DictionaryLoader, FlakyLoader

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("task_factory")]


class DependencyLoader(BDCalendarLoader):
    """Start each root independently before requesting its dependency."""

    def __init__(self, dependencies: dict[CalendarID, CalendarID]) -> None:
        """Require every root loader to reach the barrier before looking up another ID."""
        self.dependencies = dependencies
        self.ready = asyncio.Barrier(len(dependencies))
        self.calls: Counter[CalendarID] = Counter()

    async def load_calendar(
        self, calendar_id: CalendarID, manager: BDCalendarManager
    ) -> BDCalendar:
        self.calls[calendar_id] += 1
        if calendar_id in self.dependencies:
            await self.ready.wait()
            await manager.use_calendar(self.dependencies[calendar_id])
        return HardcodedBDCalendar(calendar_id, {})


@pytest.mark.parametrize("size", [2, 3])
async def test_independent_loads_reject_cycles_and_allow_retry(size: int) -> None:
    """Each waiter receives a calendar error and no work survives the cycle."""
    ids = [CalendarID(str(index)) for index in range(size)]
    loader = DependencyLoader(dict(zip(ids, ids[1:] + ids[:1], strict=True)))
    manager = BDCalendarManager((loader,))
    before = asyncio.all_tasks()
    async with asyncio.timeout(2):
        results = await asyncio.gather(
            *(manager.use_calendar(key) for key in ids), return_exceptions=True
        )
    for error in results:
        assert isinstance(error, CalendarCannotLoadException)
        assert error.code == UtilityErrorCode.E12_CALENDAR_NOT_FOUND
        assert error.calendar_id in ids
    assert not manager.cached_calendars
    assert asyncio.all_tasks() == before
    loader.dependencies.clear()
    for key in ids:
        assert (await manager.use_calendar(key)).calendar_id == key
        assert loader.calls[key] == 2


async def test_independent_loads_share_a_common_dependency() -> None:
    """Two incoming waits for a third owner do not form a cycle."""
    left, right, common = CalendarID("LEFT"), CalendarID("RIGHT"), CalendarID("COMMON")
    loader = DependencyLoader({left: common, right: common})
    manager = BDCalendarManager((loader,))
    results = await asyncio.gather(manager.use_calendar(left), manager.use_calendar(right))
    assert [calendar.calendar_id for calendar in results] == [left, right]
    assert loader.calls == {left: 1, right: 1, common: 1}
    assert set(manager.cached_calendars) == {left, right, common}


@pytest.mark.parametrize("target", ["self", "other_manager", "after_retirement"])
async def test_delegated_lookup_checks_the_load_task(target: str) -> None:
    """A child can load the same ID unless it would wait for its own parent."""
    key = CalendarID("SHARED")
    calendar = HardcodedBDCalendar(key, {})
    other = BDCalendarManager((DictionaryLoader({key: calendar}),))

    class DelegatingLoader(BDCalendarLoader):
        calls = 0

        async def load_calendar(
            self, calendar_id: CalendarID, manager: BDCalendarManager
        ) -> BDCalendar:
            self.calls += 1
            if self.calls > 1:
                return calendar
            if target == "after_retirement":
                await manager.retire_calendar(calendar_id)
            source = other if target == "other_manager" else manager
            async with asyncio.timeout(2):
                return await asyncio.create_task(source.use_calendar(calendar_id))

    loader = DelegatingLoader()
    manager = BDCalendarManager((loader,))
    if target == "self":
        with pytest.raises(CalendarCannotLoadException) as caught:
            await manager.use_calendar(key)
        assert caught.value.code == UtilityErrorCode.E12_CALENDAR_NOT_FOUND
        assert caught.value.calendar_id == key
        assert not manager.cached_calendars
    assert await manager.use_calendar(key) is calendar
    assert manager.cached_calendars[key] is calendar
    assert loader.calls == (1 if target == "other_manager" else 2)


async def test_immediate_failure_does_not_poison_retry() -> None:
    """The second request runs the loader again even when the first never suspended."""
    key = CalendarID("RETRY")
    loader = FlakyLoader()
    manager = BDCalendarManager((loader,))
    with pytest.raises(CalendarCannotLoadException):
        await manager.use_calendar(key)
    assert key not in manager.cached_calendars
    assert (await manager.use_calendar(key)).calendar_id == key
    assert loader.calls == 2


async def test_immediate_miss_and_retired_success_can_be_reloaded() -> None:
    """A declined lookup and a later successful one both release their slot."""
    key = CalendarID("NEW")
    values: dict[CalendarID, BDCalendar] = {}
    manager = BDCalendarManager((DictionaryLoader(values),))
    with pytest.raises(CalendarCannotLoadException):
        await manager.use_calendar(key)
    for _ in range(2):
        values[key] = HardcodedBDCalendar(key, {})
        assert await manager.use_calendar(key) is values[key]
        assert await manager.retire_calendar(key) == {key}

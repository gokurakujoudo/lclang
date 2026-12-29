"""Functional and year-batch calendars share strict traversal and own separate caches."""

import asyncio
from datetime import date, timedelta

import pytest

from lclang.error import DateOperationOutOfScopeException
from lclang.utils.calendar import CalendarID, DayType, YearBatchBDCalendar, def_functional_calendar


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize(
    "start, direction, gap",
    [
        (date.min, -1, 0),
        (date.max, 1, 0),
        (date(2024, 2, 28), 1, 1),
        (date(2024, 3, 1), -1, 1),
        (date(2023, 12, 30), 1, 1000),
        (date(2024, 1, 2), -1, 1000),
        (date(2023, 12, 30), 1, 1001),
        (date(2024, 1, 2), -1, 1001),
    ],
)
async def test_strict_search_probes_each_candidate_in_order_and_reuses_cache(
    batch: bool, start: date, direction: int, gap: int
) -> None:
    """Start on a business date and check the exact sequence through the last allowed day."""
    target = start + timedelta(days=direction * gap)
    matches = {start, target}
    visits: list[date] = []
    loads: list[int] = []

    def classify(day: date) -> DayType:
        visits.append(day)
        return DayType.BusinessDay if day in matches else DayType.Holiday

    class Batch(YearBatchBDCalendar):
        async def get_day_type(self, d: date) -> DayType:
            visits.append(d)
            return await super().get_day_type(d)

        async def gen_year(self, year: int) -> dict[date, DayType]:
            loads.append(year)
            return {day: DayType.BusinessDay for day in matches if day.year == year}

    name = CalendarID("SEARCH")
    calendar = Batch(name) if batch else def_functional_calendar(name, classify)
    search = calendar.next_bd if direction == 1 else calendar.prev_bd
    candidates = [
        start + timedelta(days=direction * offset) for offset in range(1, min(gap, 1000) + 1)
    ]
    expected_years = list(dict.fromkeys(day.year for day in candidates)) if batch else []
    for attempt in range(2):
        visits.clear()
        if 1 <= gap <= 1000:
            assert await search(start) == target
        else:
            with pytest.raises(DateOperationOutOfScopeException) as caught:
                await search(start)
            assert caught.value.source_calendar is calendar
            assert caught.value.source_date == start
            assert caught.value.code == ("LCL718991" if batch else "LCL711991")
        assert visits == (candidates if batch or attempt == 0 else [])
        assert loads == expected_years


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
async def test_cancelled_search_retries_the_unfinished_classification(batch: bool) -> None:
    """Cancellation during a lookup publishes neither a day nor an incomplete year."""
    entered = asyncio.Event()
    calls = 0

    async def pause_once() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await asyncio.Event().wait()

    async def classify(day: date) -> DayType:
        await pause_once()
        return DayType.BusinessDay

    class Batch(YearBatchBDCalendar):
        async def gen_year(self, year: int) -> dict[date, DayType]:
            await pause_once()
            return {date(year, 1, 1): DayType.BusinessDay}

    name = CalendarID("CANCEL")
    calendar = Batch(name) if batch else def_functional_calendar(name, classify)
    start = date(2023, 12, 31)
    pending = asyncio.create_task(calendar.next_bd(start))
    await entered.wait()
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert await calendar.next_bd(start) == date(2024, 1, 1)
    assert calls == 2

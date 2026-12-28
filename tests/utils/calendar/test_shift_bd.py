"""Direct business-day shifts share the signed mapping contract."""

from datetime import date, datetime
from typing import cast

import pytest

from lclang.error import (
    DateOperationOutOfScopeException,
    LclValidationError,
    UnappliedCalendarOperationException,
    UtilityErrorCode,
)
from lclang.utils.calendar import ALL_DAYS, ALL_WEEKDAYS, SELF_CALENDAR, at


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("day", "count", "expected"),
    [
        (date(2024, 1, 5), 0, date(2024, 1, 5)),
        (date(2024, 1, 6), 0, date(2024, 1, 8)),
        (date(2024, 1, 6), 1, date(2024, 1, 8)),
        (date(2024, 1, 6), -1, date(2024, 1, 5)),
        (date(2024, 1, 5), 2, date(2024, 1, 9)),
        (date(2024, 1, 9), -2, date(2024, 1, 5)),
    ],
)
async def test_shift_bd_counts_from_the_original_date(
    day: date, count: int, expected: date
) -> None:
    """Only a zero shift can include the starting day."""
    assert await ALL_WEEKDAYS.shift_bd(day, count) == expected
    assert await ALL_WEEKDAYS.shift_n_days(count).map_date(day) == expected


@pytest.mark.asyncio
async def test_shift_bd_crosses_a_year_end_and_skips_a_market_holiday() -> None:
    """The receiver's holiday rules apply in both directions."""
    market = ALL_WEEKDAYS - at(date(2024, 1, 1))
    friday = date(2023, 12, 29)
    tuesday = date(2024, 1, 2)
    assert await market.shift_bd(d=friday, n=1) == tuesday
    assert await market.shift_bd(tuesday, -1) == friday
    assert await market.shift_bd(date(2024, 1, 1), 0) == tuesday


@pytest.mark.asyncio
async def test_shift_bd_preserves_the_mapping_date_input_behavior() -> None:
    """Weekday navigation keeps the time when the supplied date is a datetime."""
    start = datetime(2024, 1, 5, 13, 15)
    assert await ALL_WEEKDAYS.shift_bd(start, 1) == datetime(2024, 1, 8, 13, 15)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("count", "code"),
    [
        (True, UtilityErrorCode.E13_BUSINESS_DAY_SHIFT_MUST_BE_AN_INTEGER),
        (1.5, UtilityErrorCode.E13_BUSINESS_DAY_SHIFT_MUST_BE_AN_INTEGER),
        (-101, UtilityErrorCode.E13_BUSINESS_DAY_SHIFT_EXCEEDS_PRIMITIVE_MAPPING_BOUND),
        (101, UtilityErrorCode.E13_BUSINESS_DAY_SHIFT_EXCEEDS_PRIMITIVE_MAPPING_BOUND),
    ],
)
async def test_shift_bd_preserves_count_errors(count: object, code: UtilityErrorCode) -> None:
    """Reject invalid counts before looking for any target date."""
    with pytest.raises(LclValidationError) as failure:
        await ALL_DAYS.shift_bd(date.max, cast(int, count))
    assert failure.value.code == code


@pytest.mark.asyncio
async def test_shift_bd_bounds_the_calendar_span_and_retains_failure_context() -> None:
    """A count inside the limit can still move more than 100 calendar days."""
    start = date(2024, 1, 1)
    assert await ALL_DAYS.shift_bd(start, 100) == date(2024, 4, 10)
    assert await ALL_DAYS.shift_bd(date(2024, 4, 10), -100) == start
    with pytest.raises(DateOperationOutOfScopeException) as failure:
        await ALL_WEEKDAYS.shift_bd(start, 80)
    assert failure.value.code == UtilityErrorCode.E13_SOURCE_CALENDAR_NOT_APPLIED
    assert failure.value.source_date == start
    assert failure.value.source_calendar is ALL_WEEKDAYS


@pytest.mark.asyncio
async def test_shift_bd_propagates_navigation_and_unapplied_calendar_errors() -> None:
    """Preserve failures for exhausted dates and unbound operations."""
    with pytest.raises(DateOperationOutOfScopeException) as exhausted:
        await ALL_DAYS.shift_bd(date.max, 1)
    assert exhausted.value.code == UtilityErrorCode.E11_DATE_OUT_OF_SCOPE
    assert exhausted.value.source_date == date.max
    assert exhausted.value.source_calendar is ALL_DAYS
    with pytest.raises(UnappliedCalendarOperationException) as unbound:
        await SELF_CALENDAR.shift_bd(date(2024, 1, 1), 1)
    assert unbound.value.code == UtilityErrorCode.E13_OPERATION_IS_UNAVAILABLE

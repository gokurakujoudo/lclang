"""Calendar classification and loading preserve diagnostic and control identities."""

import asyncio
from datetime import date

import pytest

from lclang.error import (
    CalendarCannotLoadException,
    CalendarLogicException,
    LclError,
    LclErrorGroup,
    UtilityErrorCode,
)
from lclang.error.calendar_exception import wrap_calendar_failure
from lclang.utils.calendar import (
    BDCalendar,
    BDCalendarManager,
    CalendarID,
    DayType,
    def_functional_calendar,
)
from tests.utils.calendar.calendar_support import DictionaryLoader


@pytest.mark.parametrize("signal", [StopIteration(), StopAsyncIteration()])
def test_calendar_wrapper_preserves_direct_iterator_termination(signal: Exception) -> None:
    """Keep both native iterator signals intact before crossing a coroutine boundary."""
    with pytest.raises(type(signal)) as caught:
        wrap_calendar_failure(signal, CalendarLogicException(CalendarID("DIRECT")))
    assert caught.value is signal


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "signal",
    [
        StopAsyncIteration("done"),
        asyncio.CancelledError("cancel"),
        CalendarLogicException(CalendarID("INNER")),
        CalendarCannotLoadException(CalendarID("DEPENDENCY")),
        ExceptionGroup("mixed", [LclError("known"), StopAsyncIteration("done")]),
        ExceptionGroup("outer", [ValueError(), ExceptionGroup("inner", [StopIteration()])]),
        BaseExceptionGroup("cancelled", [OSError(), asyncio.CancelledError()]),
    ],
)
async def test_classifier_preserves_controls_and_calendar_errors(signal: BaseException) -> None:
    """Signals, mixed groups and domain failures leave the date available for retry."""
    calls = 0

    def classify(day: date) -> DayType:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise signal
        return DayType.BusinessDay

    calendar = def_functional_calendar(CalendarID("RETRY"), classify)
    start = date(2024, 2, 28)
    with pytest.raises(type(signal)) as caught:
        await calendar.next_bd(start)
    assert caught.value is signal
    assert not calendar.defined_dates
    assert await calendar.next_bd(start) == date(2024, 2, 29)
    assert calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("loading", [False, True])
@pytest.mark.parametrize(
    "code", [None, "APP/HOLIDAY", UtilityErrorCode.E11_CALENDAR_REFERENCE_TYPE]
)
async def test_operation_keeps_code_cause_and_original_traceback(
    loading: bool, code: str | None
) -> None:
    """Keep application and builtin codes while assigning operation codes to native failures."""
    name = CalendarID("SOURCE")
    original = OSError("source") if code is None else LclError("source", code=code)

    def classify(day: date) -> DayType:
        raise original

    error: CalendarCannotLoadException | CalendarLogicException
    if loading:
        manager = BDCalendarManager((DictionaryLoader({name: original}),))
        with pytest.raises(CalendarCannotLoadException) as load:
            await manager.use_calendar(name)
        error = load.value
        assert error.code == (code or UtilityErrorCode.E12_LOAD_CALENDAR_FAILURE)
    else:
        with pytest.raises(CalendarLogicException) as logic:
            await def_functional_calendar(name, classify).next_bd(date(2024, 1, 1))
        error = logic.value
        assert error.code == (code or UtilityErrorCode.E15_CALENDAR_CALLBACK_FAILURE)
    assert error.calendar_id == name
    assert error.__cause__ is original
    trace = error.__traceback__
    while trace is not None and trace is not original.__traceback__:
        trace = trace.tb_next
    assert trace is not None


@pytest.mark.asyncio
async def test_nested_failure_keeps_domain_and_application_members_and_one_context() -> None:
    """The classifier and cache each encounter the same group on a single lookup."""
    name = CalendarID("GROUP")
    domain = CalendarCannotLoadException(CalendarID("DEPENDENCY"))
    known = LclError("holiday", code="APP/HOLIDAY")
    native = OSError("network")
    nested = ExceptionGroup("nested", [native, known])
    original = ExceptionGroup("outer", [domain, nested])

    def classify(day: date) -> DayType:
        raise original

    with pytest.raises(LclErrorGroup) as caught:
        await def_functional_calendar(name, classify).next_bd(date(2024, 1, 1))
    group = caught.value
    assert group.code == UtilityErrorCode.E15_CALENDAR_CALLBACK_FAILURE
    assert group.__cause__ is original
    assert group.__notes__ == [CalendarLogicException(name).message]
    first, second = group.exceptions
    assert first is domain
    assert isinstance(second, LclErrorGroup) and second.__cause__ is nested
    wrapped, preserved = second.exceptions
    assert isinstance(wrapped, LclError) and wrapped.code == group.code
    assert wrapped.__cause__ is native
    assert preserved is known


@pytest.mark.asyncio
@pytest.mark.parametrize("grouped", [False, True])
async def test_manager_keeps_iterator_signals_and_retries(grouped: bool) -> None:
    """A loader can terminate iteration without populating the cache or blocking a retry."""
    name = CalendarID("RETRY")
    signal = StopAsyncIteration("done")
    error = ExceptionGroup("mixed", [signal, ValueError()]) if grouped else signal
    calendar = def_functional_calendar(name, lambda day: DayType.Holiday)
    values: dict[CalendarID, BDCalendar | Exception] = {name: error}
    manager = BDCalendarManager((DictionaryLoader(values),))
    with pytest.raises(type(error)) as caught:
        await manager.use_calendar(name)
    assert caught.value is error and name not in manager.cached_calendars
    values[name] = calendar
    assert await manager.use_calendar(name) is calendar

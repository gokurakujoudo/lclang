# Business Day Calendar Reference

`lclang.utils.calendar` is an async-first, three-state calendar algebra. A
calendar maps every `datetime.date` to `DayType.BusinessDay`, `DayType.Holiday`,
or `DayType.Undefined`. Undefined means that the calendar has no opinion; it is
not another spelling for holiday.

## Identity, dates, and failures

Every `BDCalendar` has one immutable `CalendarID`. Equality, hashing, manager
caches, dependency sets, and canonical compositions use that ID. Configuration
collections are detached and read-only. Classification and mapping caches are
mutable implementation snapshots exposed through read-only views.

`get_day_type(d)` classifies a date. `next_bd(d)` starts on the following day
and `prev_bd(d)` starts on the preceding day. `this_or_next_bd(d)` and
`this_or_prev_bd(d)` retain `d` when it is already a business day.

Functional and year-batch calendars check up to `MAX_BUSINESS_DAY_GAP_DAYS`
(1,000) days in the chosen direction. A business day exactly 1,000 days away
counts. If the search reaches the limit or the end of the date range without
a match, it raises `DateOperationOutOfScopeException`. Functional calendars
reuse individual classifications. Year-batch calendars reuse loaded years.
`gen_year(year)` accepts years 1 through 9999 and may omit undefined dates.

- `DateOperationOutOfScopeException` retains `source_date` and `source_calendar`.
- `CalendarCannotLoadException` retains the requested `calendar_id`.
- `CalendarLogicException` retains the failing `calendar_id` and chains the
  original traceback.
- `UnappliedCalendarOperationException` reports a mapping without a source.

If a callback raises an LCL error, the calendar keeps its code, including
application-defined codes. For an ordinary native failure, the code identifies
the operation that failed. Inspect `__cause__` for the original exception.
An ordinary exception group keeps its member order and nesting. Each calendar
adds its context to the group once.

Cancellation and iterator termination pass through the calendar boundary.
For example, if a classifier raises `StopAsyncIteration`, the caller receives
the same exception and the next lookup can retry that date. A group containing
an iterator signal also passes through intact. Python converts `StopIteration`
escaping a coroutine to `RuntimeError` under its normal coroutine rules.

## Storage strategies

`HardcodedBDCalendar` stores an immutable explicit mapping; missing dates are
undefined. `FunctionalBDCalendar` supplies bounded traversal around an abstract
per-date classifier. `ForwardStepBDCalendar` discovers a sparse increasing
business-date sequence from `first_bd`. `YearBatchBDCalendar` loads and caches
one validated mapping per year. Custom subclasses implement the public abstract
method named by their strategy and honor the cache and failure contract.

## Calendar algebra

| Method | Operator | Meaning |
| --- | --- | --- |
| `union` | `+` | Business wins, then holiday, then undefined. |
| `intersect` | `&` | All-undefined stays undefined; any holiday vetoes. |
| `minus` | `-` | Matching subtrahend business days become holidays. |
| `fallback` | `>>` | Return the first non-undefined value in order. |
| `revert` | `~` | Exchange business and holiday; retain undefined. |

Union, intersection, and subtraction operands are sorted and deduplicated by
calendar ID. Fallback order is significant. `business_days()` removes holiday
classifications; `holidays()` removes business classifications. Repeated
filters are idempotent, and double reversal returns the original calendar.

## Builtins and factories

Total singletons are `ALL_DAYS`, `ALL_WEEKDAYS`, `MONDAYS` through `SUNDAYS`,
`BEGIN_OF_MONTHS`, `END_OF_MONTHS`, `BEGIN_OF_YEARS`, and `END_OF_YEARS`.
Nonmatching dates are holidays. `BUILTIN_CALENDARS` maps every singleton ID to
that exact object.

`at(*dates)` accepts `date`, strict `YYYYMMDD` strings, or padded integers.
`nth_day_of_month(*n)` and `nth_business_day_of_month(calendar, *n)` accept
`-31..-1` and `1..31`; negative values count backward. `range_start_days` and
`range_end_days` select boundaries of contiguous business ranges.
`def_functional_calendar` accepts sync or async classifier and dependency
callables and validates their results.

## Date mappings

For a single date, use `await calendar.shift_bd(d, n)` in Python or
`calendar.shift_bd(d, n)` in LCL. Both return the same date as
`await calendar.shift_n_days(n).map_date(d)`. LCL awaits the result for you.

Positive counts start with the first business day after `d`. Negative counts
start with the last business day before `d`. Zero keeps a business day and
moves any other date to the next business day. For example, on a Saturday,
`calendars.ALL_WEEKDAYS.shift_bd(as_of_date, -1)` returns Friday. Both `0`
and `1` return Monday.

The count must be an integer from -100 through 100. Booleans, other types
and counts outside that range raise `LclValidationError`. A valid count can
still span more than 100 calendar days, for example when you move forward
80 weekdays. That raises `DateOperationOutOfScopeException`.

The [weekend example](../tutorials/11-business-day-calendars.md#shift-one-date-in-python-and-lcl)
compares direct shifts with mappings. To distinguish an invalid count
from a date that lies too far away, check the exception type.

<!-- lclang-doc-exec -->
```python
import asyncio
from datetime import date

from lclang.error import DateOperationOutOfScopeException, LclValidationError
from lclang.utils.calendar import ALL_WEEKDAYS


async def main() -> None:
    start = date(2026, 12, 18)
    for count in (True, -101, 101):
        try:
            await ALL_WEEKDAYS.shift_bd(start, count)
        except LclValidationError:
            continue
        raise AssertionError("The offset should have failed validation")

    try:
        await ALL_WEEKDAYS.shift_bd(start, 80)
    except DateOperationOutOfScopeException as error:
        assert error.source_date == start
        assert error.source_calendar is ALL_WEEKDAYS
    else:
        raise AssertionError("Eighty weekdays span more than 100 calendar days")


asyncio.run(main())
```

Correct an invalid count before calling again. For a valid count that
exceeds the calendar span, use the source date and calendar on the
exception to identify which request needs a different scheduling rule.

`map_this_or_next(calendar=None)`, `map_this_or_prev(calendar=None)`, and
`shift_n_days(n, calendar=None)` create immutable `BDCalendarMapping` chains.
Omitting the operation calendar binds it to the source. A standalone chain may
use `SELF_CALENDAR` until `await mapping.apply(calendar)` supplies the source.

Each primitive moves at most `MAX_BUSINESS_DAY_SHIFT_DAYS` (100) calendar days;
a chain may accumulate more. Zero shift has this-or-next semantics. Positive
and negative values use strict next and previous dates. `map_date_reverse`
returns the inclusive monotonic source range mapped to a target.

`await mapping.as_calendar()` creates a `CalendarMapBDCalendar`. A target is
business only when at least one source business date maps to it.

## Named loading and retirement

`BuiltinBDCalendarLoader` returns singleton builtins.
`FileSystemHardcodedBDCalendarLoader` looks for
`<calendar-id>.calendar.json` beneath its configured directory:

```json
{
  "business_days": ["20240102", "20240103"],
  "holidays": ["20240101"]
}
```

The UTF-8 JSON object has exactly those arrays. Dates are unique strict strings
and cannot overlap. Malformed, unsafe, or non-file matches raise
`CalendarCannotLoadException`; absence lets the next loader try.

### Concurrent loads and retirement

`BDCalendarManager.use_calendar` shares a load among callers requesting the
same ID on one event loop. Cancelling one caller leaves the load running for
the others. The manager checks the returned ID and caches only successful
loads. If a loader fails or declines the ID, the next request can try again,
even when the event loop uses `asyncio.eager_task_factory`. A calendar passed
as a fallback stays out of the cache. A fallback ID starts another lookup.

`load_named_calendar(key)` bypasses the completed cache and starts or joins
a load for that ID. While this refresh runs, `use_calendar(key)` can still
return the previous cached calendar.

Loaders can request other calendars through the manager. If two loaders
start independently and each waits for the other, the manager raises
`CalendarCannotLoadException`. The same check catches longer cycles.
A loader also gets this error if it asks a child task to wait for the
loader's own pending result. The check follows the load task, so another
manager can load the same ID and a retired loader can request a fresh load.
Independent loaders can still share a common dependency.

`await manager.retire_calendar(key, replacement)` removes the cached calendar
and its direct and indirect dependants. It returns the IDs it removed. If
a dependency check pauses, the manager leaves any newer entries installed
during that check in place.

Retirement also takes effect while the first load is still running. Earlier
callers can finish with the original result. Later callers get the
replacement or start a fresh load if you omitted it. The old load cannot
overwrite the new entry. Retiring a load with no cached entry returns an
empty set.

`use_calendar_manager(loaders)` appends a builtin loader last when needed.
`use_file_system_hardcoded_calendar_loader(path)` accepts `Path` or text.

The tutorial shows [JSON calendar loading from CLI configuration](../tutorials/11-business-day-calendars.md#load-a-json-calendar-from-cli-configuration)
and [database overrides loaded by year](../tutorials/11-business-day-calendars.md#load-database-overrides-one-year-at-a-time).

## LCL exposure

Canonical Frames expose the manager helpers and a read-only `calendars`
namespace from `LCL_BUILTINS`. It contains `DayType`, all factories, and every
singleton. Use `calendars.DayType.BusinessDay`. Standard `iter`, `text`, `data`,
and `json` namespaces also live in `LCL_BUILTINS`; `LCL_ROOT` contains only
definition-scoped `lhs()`.

See [errors and diagnostic codes](errors.md) for exception fields, specific
codes, cause chains, and executable troubleshooting examples. Ordinary library
validation uses `LclValidationError`; native callback and operation failures
retain their original exception in `__cause__`.

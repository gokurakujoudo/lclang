"""Concurrent named-calendar loading and retirement manager.

Defines ``BDCalendarManager``, ``load_from_sources`` and ``use_calendar_manager``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping, Set
from types import MappingProxyType
from typing import final

from lclang.error import LclError, LclUtilityError, UtilityErrorCode
from lclang.error.calendar_exception import (
    CalendarCannotLoadException,
    CalendarLogicException,
    wrap_calendar_failure,
)
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_async_failure, guard_constructor, guard_failure
from lclang.utils.calendar.business_calendar import BDCalendar
from lclang.utils.calendar.calendar_date_operation import CALENDAR_ERRORS
from lclang.utils.calendar.calendar_type import CalendarID
from lclang.utils.calendar.loading.builtin_calendar_loader import BuiltinBDCalendarLoader
from lclang.utils.calendar.loading.calendar_loader import BDCalendarLoader
from lclang.utils.task_wait import track_task_owner, track_task_wait


@guard_constructor(LclValidationError, UtilityErrorCode.E12_CALENDAR_LOADING_NATIVE_FAILURE)
@final
class BDCalendarManager:
    """Coordinate calendar loaders, successful cache entries, and retirement.

    :param loaders: Ordered loader instances.
    """

    __slots__ = ("_cached_calendars", "_flights", "cached_calendars", "loaders")

    def __init__(self, loaders: Iterable[BDCalendarLoader]) -> None:
        """Create an empty manager cache with ordered loaders.

        :param loaders: Ordered loader instances.
        :returns: ``None``.
        :raises LclValidationError: If an item is not a calendar loader.
        """
        values = tuple(loaders)
        if any(not isinstance(loader, BDCalendarLoader) for loader in values):
            raise LclValidationError(
                "calendar manager loaders must be BDCalendarLoader values",
                code=UtilityErrorCode.E12_CALENDAR_MANAGER_LOADERS_MUST_BE_BDCALENDARLOADER_VALUES,
            )
        self.loaders = values
        self._cached_calendars: dict[CalendarID, BDCalendar] = {}
        self.cached_calendars: Mapping[CalendarID, BDCalendar] = MappingProxyType(
            self._cached_calendars
        )
        self._flights: dict[
            tuple[asyncio.AbstractEventLoop, CalendarID],
            asyncio.Task[BDCalendar | None],
        ] = {}

    @guard_async_failure(LclUtilityError, UtilityErrorCode.E12_CALENDAR_LOADING_NATIVE_FAILURE)
    async def use_calendar(
        self,
        calendar_id: CalendarID,
        fallback: BDCalendar | CalendarID | None = None,
    ) -> BDCalendar:
        """Return a cached, loaded, or fallback calendar.

        :param calendar_id: Requested calendar identifier.
        :param fallback: Calendar, calendar ID, or ``None``.
        :returns: Resolved calendar instance.
        :raises LclValidationError: If *calendar_id* is not non-empty text.
        :raises CalendarCannotLoadException: If no loader or fallback resolves it.
        """
        if not isinstance(calendar_id, str) or not calendar_id:
            raise LclValidationError(
                "calendar ID must be non-empty text",
                code=UtilityErrorCode.E12_CALENDAR_ID_MUST_BE_NON_EMPTY_TEXT,
            )
        selected_id = CalendarID(calendar_id)
        cached = self._cached_calendars.get(selected_id)
        if cached is not None:
            return cached
        loaded = await self.load_named_calendar(selected_id)
        if loaded is not None:
            return loaded
        if isinstance(fallback, BDCalendar):
            return fallback
        if isinstance(fallback, str):
            return await self.use_calendar(CalendarID(fallback))
        raise CalendarCannotLoadException(selected_id, code=UtilityErrorCode.E12_CALENDAR_NOT_FOUND)

    @guard_async_failure(LclUtilityError, UtilityErrorCode.E12_CALENDAR_LOADING_NATIVE_FAILURE)
    async def load_named_calendar(self, calendar_id: CalendarID) -> BDCalendar | None:
        """Start or join a load without consulting the completed cache.

        Each event loop shares one task per ID until completion or retirement.
        Cancelling a waiter leaves the task running for the other callers.

        :param calendar_id: Requested calendar identifier.
        :returns: Loaded calendar or ``None`` when every loader declines it.
        :raises CalendarCannotLoadException: If loaders form a dependency cycle,
            a loader fails, or a loader returns a wrong ID.
        """
        flight_key = (asyncio.get_running_loop(), calendar_id)

        async def load_and_cache() -> BDCalendar | None:
            """Publish and release a load only while it owns this cache slot.

            :returns: The loader result, even if retirement detached this task.
            :raises CalendarCannotLoadException: If a loader fails or returns a wrong ID.
            """
            current = asyncio.current_task()
            try:
                with track_task_owner(calendar_id):
                    calendar = await load_from_sources(self, calendar_id)
                if calendar is not None and self._flights.get(flight_key) is current:
                    self._cached_calendars[calendar_id] = calendar
                return calendar
            finally:
                if self._flights.get(flight_key) is current:
                    del self._flights[flight_key]

        task = self._flights.get(flight_key)
        if task is None:
            # Register the task before even an immediate loader can finish.
            task = asyncio.create_task(load_and_cache(), eager_start=False)
            self._flights[flight_key] = task
        with track_task_wait(task, calendar_id) as cycle:
            if cycle:
                raise CalendarCannotLoadException(
                    calendar_id, code=UtilityErrorCode.E12_CALENDAR_NOT_FOUND
                )
            return await asyncio.shield(task)

    @guard_async_failure(LclUtilityError, UtilityErrorCode.E12_CALENDAR_LOADING_NATIVE_FAILURE)
    async def retire_calendar(
        self,
        calendar_id: CalendarID,
        replace_by: BDCalendar | None = None,
    ) -> Set[CalendarID]:
        """Detach named loads and remove the cached calendar and its dependants.

        Inspect the original entries before changing the cache. A concurrent
        replacement survives even when its ID equals the original calendar's.
        Callers already waiting on a detached load still receive its result.

        :param calendar_id: Cache key to retire.
        :param replace_by: Optional replacement stored beneath the retired key.
        :returns: Immutable set of removed cache keys.
        :raises CalendarLogicException: If dependency inspection fails unexpectedly.
        """
        removed: set[CalendarID] = set()
        if calendar_id in self._cached_calendars:
            snapshot = self._cached_calendars.copy()
            dependants: dict[CalendarID, list[CalendarID]] = {}
            for key, calendar in snapshot.items():
                if key == calendar_id:
                    continue
                try:
                    dependencies = await calendar.get_dependency_ids()
                except Exception as error:
                    failure = wrap_calendar_failure(
                        error,
                        CalendarLogicException(
                            calendar.calendar_id,
                            code=(
                                error.code
                                if isinstance(error, LclError)
                                else UtilityErrorCode.E12_RETIRE_CALENDAR_FAILURE
                            ),
                        ),
                    )
                    raise failure from failure.__cause__
                for dependency in dependencies:
                    dependants.setdefault(dependency, []).append(key)
            if self._cached_calendars.get(calendar_id) is not snapshot[calendar_id]:
                return frozenset()
            pending = [calendar_id]
            while pending:
                key = pending.pop()
                if self._cached_calendars.get(key) is not snapshot[key]:
                    continue
                removed.add(key)
                del self._cached_calendars[key]
                pending.extend(dependants.get(key, ()))
        for flight_key in tuple(self._flights):
            if flight_key[1] == calendar_id or flight_key[1] in removed:
                del self._flights[flight_key]
        if replace_by is not None:
            self._cached_calendars[calendar_id] = replace_by
        return frozenset(removed)


async def load_from_sources(
    manager: BDCalendarManager, calendar_id: CalendarID
) -> BDCalendar | None:
    """Ask each loader for the calendar in order and verify the first match.

    :param manager: Manager that owns the loader sequence and resolves dependencies.
    :param calendar_id: ID each loader must match.
    :returns: Matching calendar or ``None`` if every loader declines the ID.
    :raises CalendarCannotLoadException: If a loader fails or returns a wrong ID.
    """
    for loader in manager.loaders:
        try:
            calendar = await loader.load_calendar(calendar_id, manager)
        except CALENDAR_ERRORS:
            raise
        except Exception as error:
            failure = wrap_calendar_failure(
                error,
                CalendarCannotLoadException(
                    calendar_id,
                    code=(
                        error.code
                        if isinstance(error, LclError)
                        else UtilityErrorCode.E12_LOAD_CALENDAR_FAILURE
                    ),
                ),
            )
            raise failure from failure.__cause__
        if calendar is None:
            continue
        if calendar.calendar_id != calendar_id:
            mismatch = LclValidationError(
                "loader returned a mismatched calendar ID",
                code=UtilityErrorCode.E12_LOADER_RETURNED_A_MISMATCHED_CALENDAR_ID,
            )
            failure = wrap_calendar_failure(
                mismatch,
                CalendarCannotLoadException(
                    calendar_id, code=UtilityErrorCode.E12_LOAD_CALENDAR_FAILURE
                ),
            )
            raise failure from failure.__cause__
        return calendar
    return None


@guard_failure(LclUtilityError, UtilityErrorCode.E12_CALENDAR_LOADING_NATIVE_FAILURE)
def use_calendar_manager(loaders: Iterable[BDCalendarLoader]) -> BDCalendarManager:
    """Create a manager with a builtin loader last.

    :param loaders: Ordered application loaders.
    :returns: Calendar manager with builtin fallback loading.
    """
    values = list(loaders)
    if not any(isinstance(loader, BuiltinBDCalendarLoader) for loader in values):
        values.append(BuiltinBDCalendarLoader())
    return BDCalendarManager(values)

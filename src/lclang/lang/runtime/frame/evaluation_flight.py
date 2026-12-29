"""Pending waits and dependency paths for Frame evaluations.

Defines ``wait_for_definition``, ``internal_refresh_definition``, ``internal_run_refresh``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from lclang.error import LclCircularDependencyError, RuntimeErrorCode
from lclang.error.native_wrap import is_ordinary_failure
from lclang.lang.common.source_location import SourceSpan
from lclang.utils.task_wait import track_task_wait


async def wait_for_definition(
    task: asyncio.Task[object], name: str, span: SourceSpan | None = None
) -> object:
    """Reject re-entry and concurrent wait cycles before joining a shared task.

    :param task: Owner of the initial evaluation or refresh.
    :param name: Definition requested by evaluation.
    :param span: Optional source span of the requesting name.
    :returns: The result of the shielded evaluation.
    :raises LclCircularDependencyError: If the wait would close a dependency cycle.
    """
    with track_task_wait(task, name) as cycle:
        if cycle:
            raise LclCircularDependencyError(
                f"circular dependency: {' -> '.join(cycle)}",
                span=span,
                code=RuntimeErrorCode.E33_CHECK_CYCLE_FAILURE,
            )
        return await asyncio.shield(task)


async def internal_refresh_definition(
    name: str,
    inflight: dict[str, asyncio.Task[object]],
    refreshes: dict[str, asyncio.Task[object]],
    evaluate: Callable[[str], Awaitable[object]],
    ensure_open: Callable[[], None],
) -> object:
    """Join or create one shielded recalculation flight.

    :param name: Definition selected for recalculation.
    :param inflight: Initial/refresh tasks visible to ordinary requests.
    :param refreshes: Active recalculation tasks by definition.
    :param evaluate: Callback performing a fresh definition evaluation.
    :param ensure_open: Lifecycle callback checked before task creation.
    :returns: Recalculated value.
    """
    refresh = refreshes.get(name)
    if refresh is None:
        initial = inflight.get(name)
        if initial is not None:
            try:
                await wait_for_definition(initial, name)
            except LclCircularDependencyError:
                raise
            except asyncio.CancelledError:
                if not initial.cancelled():
                    raise
            except Exception as error:
                if not is_ordinary_failure(error):
                    raise
        refresh = refreshes.get(name)
        if refresh is None:
            ensure_open()
            refresh = asyncio.create_task(
                internal_run_refresh(name, refreshes, evaluate), eager_start=False
            )
            inflight[name] = refresh
            refreshes[name] = refresh
    return await wait_for_definition(refresh, name)


async def internal_run_refresh(
    name: str,
    refreshes: dict[str, asyncio.Task[object]],
    evaluate: Callable[[str], Awaitable[object]],
) -> object:
    """Evaluate one refresh and remove its refresh-only registration.

    :param name: Definition selected for recalculation.
    :param refreshes: Active recalculation tasks by definition.
    :param evaluate: Callback performing the fresh evaluation.
    :returns: Recalculated value.
    """
    try:
        return await evaluate(name)
    finally:
        refreshes.pop(name, None)

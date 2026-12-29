"""Pending waits and dependency paths for Frame evaluations.

Defines ``wait_for_definition``, ``DefinitionTasks``, ``PendingEvaluation``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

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


@dataclass(frozen=True, slots=True)
class PendingEvaluation:
    """Identify a pending task and why its owner started it.

    :param task: Single task shared by readers of this name.
    :param refresh: Whether recalculation callers can join it immediately.
    """

    task: asyncio.Task[object]
    refresh: bool


class DefinitionTasks:
    """Register one task per name on the owning Frame's event loop."""

    def __init__(self) -> None:
        """Start with no active definitions."""
        self._pending: dict[str, PendingEvaluation] = {}

    def find_task(self, name: str) -> asyncio.Task[object] | None:
        """Look up pending work without joining it.

        :param name: Local definition name.
        :returns: Active task or ``None``.
        """
        pending = self._pending.get(name)
        return None if pending is None else pending.task

    def start_task(
        self, name: str, evaluate: Callable[[str], Awaitable[object]], *, refresh: bool
    ) -> asyncio.Task[object]:
        """Register a task before it can run, including under eager task factories.

        :param name: Local definition with no active task.
        :param evaluate: Operation that publishes the value and dependency trace.
        :param refresh: Whether the caller requested recalculation.
        :returns: Task to join through :func:`wait_for_definition`.
        """
        task = asyncio.create_task(self.run_evaluation(name, evaluate), eager_start=False)
        self._pending[name] = PendingEvaluation(task, refresh)
        return task

    async def run_evaluation(
        self, name: str, evaluate: Callable[[str], Awaitable[object]]
    ) -> object:
        """Release this registration on success, failure or cancellation.

        :param name: Definition owned by the current task.
        :param evaluate: Publication callback on its Frame.
        :returns: The new result.
        :raises Exception: If the definition fails.
        """
        try:
            return await evaluate(name)
        finally:
            self._pending.pop(name)

    async def refresh(
        self,
        name: str,
        evaluate: Callable[[str], Awaitable[object]],
        ensure_open: Callable[[], None],
    ) -> object:
        """Wait for first publication, then start or join one recalculation.

        :param name: Definition selected by the caller.
        :param evaluate: Operation to run if a new refresh is needed.
        :param ensure_open: Recheck the owner after a potentially suspending wait.
        :returns: Result shared by all callers of this refresh.
        :raises LclCircularDependencyError: If the wait introduces a cycle.
        :raises Exception: If the owner closes or recalculation fails.
        """
        pending = self._pending.get(name)
        # After cancellation a reader can install another initial task before
        # this waiter resumes. Only a refresh can satisfy a refresh request.
        while pending is not None and not pending.refresh:
            try:
                await wait_for_definition(pending.task, name)
            except LclCircularDependencyError:
                raise
            except asyncio.CancelledError:
                if not pending.task.cancelled():
                    raise
            except Exception as error:
                if not is_ordinary_failure(error):
                    raise
            pending = self._pending.get(name)
        if pending is None:
            ensure_open()
            task = self.start_task(name, evaluate, refresh=True)
        else:
            task = pending.task
        return await wait_for_definition(task, name)

    async def cancel_all(self) -> None:
        """Settle owned tasks before resource cleanup, even if they never started."""
        tasks = [entry.task for entry in self._pending.values()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._pending.clear()

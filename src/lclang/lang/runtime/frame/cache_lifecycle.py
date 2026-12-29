"""Frame lifecycle state, cache ownership, and resource cleanup.

Defines ``InternalFrameLifecycle``, ``internal_close_resource``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from lclang.error import LclClosedFrameError, LclEvaluationError, RuntimeErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.failure_aggregation import combine_failures
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.error.operation_guard import guard_async_failure, guard_constructor, guard_failure
from lclang.lang.common.source_location import SourceSpan
from lclang.utils.awaitable_resolution import resolve_awaitable


@guard_constructor(LclValidationError, RuntimeErrorCode.E36_FRAME_CLEANUP_NATIVE_FAILURE)
class InternalFrameLifecycle:
    """Own Frame cache commits, closure state, and resource retirement.

    .. note::
       Binding replacement never changes the order or ownership of earlier acquisitions.
    """

    def __init__(
        self,
        results: dict[str, object],
        failures: dict[str, Exception],
        inflight: dict[str, asyncio.Task[object]],
        refreshes: dict[str, asyncio.Task[object]],
        clear_dependencies: Callable[[], None],
    ) -> None:
        """Attach mutable Frame-owned state without copying it.

        :param results: Successful definition snapshots.
        :param failures: Failed definition snapshots.
        :param inflight: Active initial evaluation tasks.
        :param refreshes: Active recalculation tasks.
        :param clear_dependencies: Callback clearing committed traces.
        """
        self.results = results
        self.failures = failures
        self.inflight = inflight
        self.refreshes = refreshes
        self.clear_dependencies = clear_dependencies
        self.acquisitions: dict[int, tuple[object, bool]] = {}
        self.closing = False
        self.closed = False
        self.close_task: asyncio.Task[BaseException | None] | None = None

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E36_FRAME_CLEANUP_NATIVE_FAILURE)
    def ensure_open(self, span: SourceSpan | None) -> None:
        """Reject operations once closing has begun.

        :param span: Optional source location for the lifecycle error.
        :raises LclClosedFrameError: If the Frame is closing or closed.
        """
        if self.closing or self.closed:
            raise LclClosedFrameError(
                "Frame is closed", span=span, code=RuntimeErrorCode.E36_FRAME_IS_CLOSED
            )

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E36_FRAME_CLEANUP_NATIVE_FAILURE)
    def commit_result(self, name: str, result: object, *, borrowed: bool) -> None:
        """Publish a snapshot without moving or reclaiming an earlier acquisition.

        :param name: Evaluated definition name.
        :param result: Successful value to cache.
        :param borrowed: Whether another owner already holds this value.
        """
        self.acquisitions.setdefault(id(result), (result, borrowed))
        self.results[name] = result
        self.failures.pop(name, None)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E36_FRAME_CLEANUP_NATIVE_FAILURE)
    def commit_failure(self, name: str, error: Exception) -> None:
        """Replace a snapshot while retaining every earlier acquisition for cleanup.

        :param name: Evaluated definition name.
        :param error: Failure to cache for later requests.
        """
        self.results.pop(name, None)
        self.failures[name] = error

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E36_FRAME_CLEANUP_NATIVE_FAILURE)
    async def close(self) -> None:
        """Join or create the shielded single-flight close task."""
        task = self.close_task
        if task is None:
            self.closing = True
            task = asyncio.create_task(self.internal_run_close())
            self.close_task = task
        failure = await asyncio.shield(task)
        if failure is not None:
            raise failure from failure.__cause__

    async def internal_run_close(self) -> BaseException | None:
        """Cancel work, close unique resources, and clear all owned state.

        :returns: The retained cleanup failure, or None after clean closure.
        """
        errors: list[BaseException] = []
        try:
            tasks = set(self.inflight.values())
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            for resource, borrowed in reversed(self.acquisitions.values()):
                if borrowed:
                    continue
                try:
                    await internal_close_resource(resource)
                except BaseException as cleanup_error:
                    errors.append(cleanup_error)
        finally:
            self.results.clear()
            self.failures.clear()
            self.inflight.clear()
            self.refreshes.clear()
            self.acquisitions.clear()
            self.clear_dependencies()
            self.closing = False
            self.closed = True
        failure: BaseException | None = None
        for error in errors:
            cleanup = (
                wrap_failure(
                    error,
                    LclEvaluationError,
                    RuntimeErrorCode.E36_RESOURCE_CLEANUP_FAILURE,
                    message="Frame cleanup failed",
                )
                if is_ordinary_failure(error)
                else error
            )
            failure = combine_failures(
                failure, cleanup, code=RuntimeErrorCode.E36_MULTIPLE_CLEANUP_FAILURES
            )
        return failure


async def internal_close_resource(resource: object) -> None:
    """Invoke one resource's asynchronous or synchronous close operation.

    :param resource: Opaque cached value that may expose ``aclose`` or ``close``.
    """
    operation: Callable[[], object] | None = None
    async_close = getattr(resource, "aclose", None)
    if callable(async_close):
        operation = async_close
    else:
        sync_close = getattr(resource, "close", None)
        if callable(sync_close):
            operation = sync_close
    if operation is not None:
        await resolve_awaitable(operation())

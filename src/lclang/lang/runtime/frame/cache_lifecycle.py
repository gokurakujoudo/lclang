"""Frame lifecycle state, cache ownership, and resource cleanup.

Defines ``CachedValue``, ``CachedFailure``, ``FrameCache``, ``close_resource``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from types import TracebackType

from lclang.error import LclClosedFrameError, LclEvaluationError, RuntimeErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.failure_aggregation import combine_failures
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.error.operation_guard import guard_async_failure, guard_constructor, guard_failure
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.runtime.frame.dependency_tracker import DefinitionEvidence
from lclang.lang.runtime.frame.evaluation_flight import DefinitionTasks
from lclang.utils.awaitable_resolution import resolve_awaitable


@dataclass(frozen=True, slots=True)
class CachedValue:
    """Represent a successful publication, including None or an exception as data.

    :param value: Exact result returned by the interpreter.
    :param evidence: Dependency evidence for this result.
    """

    value: object
    evidence: DefinitionEvidence


@dataclass(frozen=True, slots=True)
class CachedFailure:
    """Keep the original traceback even when readers re-raise the same exception.

    :param error: Ordinary failure shared by readers of the definition.
    :param traceback: Evaluation frames recorded before the first reader resumes.
    :param evidence: Dependency evidence for this failure.
    """

    error: Exception
    traceback: TracebackType | None
    evidence: DefinitionEvidence


@guard_constructor(LclValidationError, RuntimeErrorCode.E36_FRAME_CLEANUP_NATIVE_FAILURE)
class FrameCache:
    """Own Frame cache commits, closure state, and resource retirement.

    .. note::
       Binding replacement never changes the order or ownership of earlier acquisitions.
    """

    def __init__(self) -> None:
        """Create empty caches and a task registry for a single event loop."""
        self._published: dict[str, CachedValue | CachedFailure] = {}
        self.tasks = DefinitionTasks()
        self._acquisitions: dict[int, tuple[object, bool]] = {}
        self.closing = False
        self.closed = False
        self._close_task: asyncio.Task[BaseException | None] | None = None

    def lookup(self, name: str) -> CachedValue | CachedFailure | None:
        """Read the latest publication, including during a refresh.

        :param name: Local definition selected by the requesting Frame.
        :returns: An immutable entry or ``None`` before publication.
        """
        return self._published.get(name)

    def has_acquired(self, identity: int) -> bool:
        """Check acquisition history, including retired and borrowed results.

        :param identity: Python object identity for a live candidate value.
        :returns: Whether this cache already tracks the candidate.
        """
        return identity in self._acquisitions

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
    def commit_result(
        self, name: str, result: object, evidence: DefinitionEvidence, *, borrowed: bool
    ) -> None:
        """Publish a snapshot without moving or reclaiming an earlier acquisition.

        :param name: Evaluated definition name.
        :param result: Successful value to cache.
        :param evidence: Dependencies observed by the same evaluation.
        :param borrowed: Whether another owner already holds this value.
        """
        self._acquisitions.setdefault(id(result), (result, borrowed))
        self._published[name] = CachedValue(result, evidence)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E36_FRAME_CLEANUP_NATIVE_FAILURE)
    def commit_failure(self, name: str, error: Exception, evidence: DefinitionEvidence) -> None:
        """Replace a snapshot while retaining every earlier acquisition for cleanup.

        :param name: Evaluated definition name.
        :param error: Failure to cache for later requests.
        :param evidence: Dependencies observed before the failure.
        """
        self._published[name] = CachedFailure(error, error.__traceback__, evidence)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E36_FRAME_CLEANUP_NATIVE_FAILURE)
    async def close(self) -> None:
        """Join or create the shielded single-flight close task."""
        task = self._close_task
        if task is None:
            self.closing = True
            task = asyncio.create_task(self.run_close())
            self._close_task = task
        failure = await asyncio.shield(task)
        if failure is not None:
            raise failure from failure.__cause__

    async def run_close(self) -> BaseException | None:
        """Cancel work, close unique resources, and clear all owned state.

        :returns: The retained cleanup failure, or None after clean closure.
        """
        errors: list[BaseException] = []
        try:
            await self.tasks.cancel_all()
            for resource, borrowed in reversed(self._acquisitions.values()):
                if borrowed:
                    continue
                try:
                    await close_resource(resource)
                except BaseException as cleanup_error:
                    errors.append(cleanup_error)
        finally:
            self._published.clear()
            self._acquisitions.clear()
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


async def close_resource(resource: object) -> None:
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

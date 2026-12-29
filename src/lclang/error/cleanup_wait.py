"""Settle owned asynchronous cleanup before returning any pending control signal.

Defines ``collect_cleanup``, ``settle_cleanup``.
"""

import asyncio
from collections.abc import Awaitable

from lclang.error.codes.e0_general_error_code import GeneralErrorCode
from lclang.error.exception_base import LclError
from lclang.error.failure_aggregation import combine_failures
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure


async def collect_cleanup(
    task: asyncio.Future[None] | asyncio.Future[BaseException | None],
    *,
    code: str = GeneralErrorCode.E21_GROUP,
) -> tuple[BaseException | None, BaseException | None]:
    """Wait for owned work without forwarding waiter cancellation to it.

    :param task: Cleanup task that either raises its failure or returns it for inspection.
    :param code: Owner's aggregation code for successive interruptions.
    :returns: Waiter interruptions and the separate cleanup failure, if any.
    """
    pending: BaseException | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except BaseException as error:
            pending = combine_failures(pending, error, code=code)
    try:
        # Re-raising via result() would replace the cleanup's own context
        # with the exception the waiter is handling.
        failure = task.exception()
        return pending, failure if failure is not None else task.result()
    except BaseException as error:
        return pending, error


async def settle_cleanup(
    operation: Awaitable[None],
    *,
    error_type: type[LclError] = LclError,
    code: str = GeneralErrorCode.E21_GROUP_MEMBER,
) -> BaseException | None:
    """Settle owned cleanup through repeated waiter cancellation.

    :param operation: Cleanup work whose completion the caller owns.
    :param error_type: Owner-selected family for native cleanup failures.
    :param code: Owner-selected code for native cleanup failures.
    :returns: Retained cancellation/cleanup failure, or None after success.
    """
    try:
        task = asyncio.ensure_future(operation)
    except Exception as error:
        return wrap_failure(error, error_type, code)
    pending, outcome = await collect_cleanup(task)
    if outcome is None:
        return pending
    cleanup = wrap_failure(outcome, error_type, code) if is_ordinary_failure(outcome) else outcome
    return combine_failures(pending, cleanup)

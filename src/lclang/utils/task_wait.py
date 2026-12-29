"""Track pending waits between asyncio tasks.

Defines ``TASK_WAITS``, ``ACTIVE_OWNERS``, ``track_task_owner`` and ``track_task_wait``.
"""

import asyncio
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import cast
from weakref import ReferenceType, ref

# Each running task can wait directly on one owner at a time. Task identities
# keep loops separate. Labels are unitless and only describe a detected cycle.
TASK_WAITS: dict[asyncio.Task[object], tuple[asyncio.Task[object], str]] = {}

type OwnerPath = tuple[tuple[ReferenceType[asyncio.Task[object]], str], ...]

# Child tasks inherit their owners' identities and unitless diagnostic labels.
# Weak references let completed owners go even when their children outlive them.
ACTIVE_OWNERS: ContextVar[OwnerPath] = ContextVar("lclang_active_owners", default=())


@contextmanager
def track_task_owner(name: str) -> Generator[None]:
    """Expose the current owner to child tasks created by application callbacks.

    :param name: Diagnostic label for the work this task owns.
    :returns: A scope that restores the previous owner path on exit.
    """
    task = cast(asyncio.Task[object], asyncio.current_task())
    with ACTIVE_OWNERS.set((*ACTIVE_OWNERS.get(), (ref(task), name))):
        yield


@contextmanager
def track_task_wait(task: asyncio.Task[object], name: str) -> Generator[tuple[str, ...]]:
    """Check a direct wait and retain its edge only while the caller awaits.

    :param task: Shared owner the current task is about to await.
    :param name: Diagnostic label for the target work.
    :returns: A closed path if the caller must reject this wait, otherwise
        an empty tuple. Exiting the scope removes the edge even on cancellation.
    """
    caller = asyncio.current_task()
    if task.done() or caller is None:
        yield ()
        return
    target = task
    path = [name]
    while target is not caller:
        edge = TASK_WAITS.get(target)
        if edge is None:
            break
        target, label = edge
        path.append(label)
    else:
        yield (*path, name)
        return
    # A callback awaiting its own child task has no direct edge in TASK_WAITS.
    owners = ACTIVE_OWNERS.get()
    for start, (owner, _) in enumerate(owners):
        if owner() is task:
            yield (*(label for _, label in owners[start:]), name)
            return
    TASK_WAITS[caller] = (task, name)
    try:
        yield ()
    finally:
        del TASK_WAITS[caller]

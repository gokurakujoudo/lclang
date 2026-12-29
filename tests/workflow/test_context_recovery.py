"""Context entry, reverse unwinding and recovery in workflow execution."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import cast

import pytest

import lclang.workflow as wf
from lclang.error import LclStateError, WorkflowException
from lclang.lang import define_frame
from tests.workflow.execution_support import NumberArgs, NumberOutputs, execution_context


class CoverFailure(wf.FailureCoveringContextTask[NumberArgs, NumberOutputs]):
    """Cover one inner exception and record housekeeping events."""

    def __init__(self, events: list[str]) -> None:
        """Retain the event collector."""
        self.events = events

    async def acquire(
        self,
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        """Acquire one synthetic resource."""
        del context, status_mgr
        self.events.append("acquire")
        return NumberOutputs(args.value)

    async def handle_exception(
        self,
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
        resource: NumberOutputs,
        exception: Exception,
    ) -> None:
        """Confirm the expected inner exception."""
        del context, args, status_mgr, resource
        assert exception.__cause__ is not None and str(exception.__cause__) == "covered"
        self.events.append("handle")

    async def release(
        self,
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
        resource: NumberOutputs,
    ) -> None:
        """Record deterministic cleanup."""
        del context, args, status_mgr, resource
        self.events.append("release")


@pytest.mark.asyncio
async def test_covering_context_wraps_failure_and_continues_to_sibling() -> None:
    """Covered failure performs housekeeping, remains visible, and permits the sibling."""
    events: list[str] = []
    source = wf.define_variable[int]("source")

    async def fail_action(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        """Raise the covered error."""
        del context, args, status_mgr
        raise ValueError("covered")

    async def sibling_action(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        """Record the sibling invocation."""
        del context, status_mgr
        events.append("sibling")
        return NumberOutputs(args.value)

    covering = wf.define_context_task(
        "cover",
        "Cover failure",
        CoverFailure(events),
        NumberArgs(source.quote),
    )
    failed = wf.define_task(
        "failed",
        "Failed child",
        task_action=fail_action,
        args_mapping=NumberArgs(source.quote),
        context_tasks=[covering],
    )
    sibling = wf.define_task(
        "sibling",
        "Later sibling",
        task_action=sibling_action,
        args_mapping=NumberArgs(source.quote),
    )
    root = wf.define_task("root", "Root", children=[failed, sibling])

    async with define_frame(preset={"source": 3}) as frame:
        result = await wf.define_workflow("Covered", root).execute(execution_context(frame))

    assert events == ["acquire", "handle", "release", "sibling"]
    assert result.execution_status.status is wf.ExecutionStatus.FAILURE_COVERED
    root_status = result.execution_status.sub_tasks[0]
    assert root_status.sub_tasks[0].status is wf.ExecutionStatus.FAILURE_COVERED
    assert root_status.sub_tasks[1].status is wf.ExecutionStatus.SUCCESS


@pytest.mark.asyncio
@pytest.mark.parametrize("identifier", ["enter", "exit", "inner"])
async def test_uncaught_context_failure_retains_its_origin(identifier: str) -> None:
    """Every async context boundary records its own ordinary failure origin."""
    source = wf.define_variable[int]("source")

    @asynccontextmanager
    async def fail_enter(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> AsyncGenerator[NumberOutputs]:
        del context, args, status_mgr
        raise ValueError("enter failed")
        yield NumberOutputs(0)  # type: ignore[unreachable]

    @asynccontextmanager
    async def fail_exit(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> AsyncGenerator[NumberOutputs]:
        del context, status_mgr
        try:
            yield NumberOutputs(args.value)
        finally:
            raise ValueError("exit failed")

    @asynccontextmanager
    async def pass_through(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> AsyncGenerator[NumberOutputs]:
        del context, status_mgr
        yield NumberOutputs(args.value)

    async def fail_action(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        del context, args, status_mgr
        raise ValueError("inner failed")

    context_factory = {"enter": fail_enter, "exit": fail_exit, "inner": pass_through}[identifier]
    action = fail_action if identifier == "inner" else None
    message = f"{identifier} failed"
    context_task = wf.define_context_task(
        f"{identifier}_context",
        "Context",
        context_factory,
        NumberArgs(source.quote),
    )
    context_tasks = [context_task]
    if identifier == "enter":
        context_tasks.append(
            wf.define_context_task(
                "later_context",
                "Later context",
                pass_through,
                NumberArgs(source.quote),
            )
        )
    task = wf.define_task(
        f"{identifier}_task",
        "Task",
        task_action=action,
        args_mapping=None if action is None else NumberArgs(source.quote),
        context_tasks=context_tasks,
    )
    async with define_frame(preset={"source": 1}) as frame:
        result = await wf.define_workflow("Workflow", task).execute(execution_context(frame))
        failure = cast(WorkflowException, await frame.get("__exception__"))
    assert failure.exception.__cause__ is not None and str(failure.exception.__cause__) == message
    assert result.execution_status.status is wf.ExecutionStatus.ERROR


@pytest.mark.asyncio
async def test_failure_covering_base_hooks_and_clean_scope() -> None:
    """The recovery template requires key hooks and permits optional release."""
    base = wf.FailureCoveringContextTask[NumberArgs, NumberOutputs]()
    manager = wf.ExecutionStatusManager("context")
    context = cast(wf.TaskContext, object())
    with pytest.raises(LclStateError):
        await base.acquire(context, NumberArgs(1), manager)
    with pytest.raises(LclStateError):
        await base.handle_exception(
            context,
            NumberArgs(1),
            manager,
            NumberOutputs(1),
            ValueError("broken"),
        )

    class CleanContext(wf.FailureCoveringContextTask[NumberArgs, NumberOutputs]):
        """Acquire successfully and inherit no-op release."""

        async def acquire(
            self,
            context: wf.TaskContext,
            args: NumberArgs,
            status_mgr: wf.ExecutionStatusManager,
        ) -> NumberOutputs:
            """Return a clean resource."""
            del context, status_mgr
            return NumberOutputs(args.value)

    async with CleanContext().scope(context, NumberArgs(2), manager) as resource:
        assert resource == NumberOutputs(2)
    assert manager.current.status is wf.ExecutionStatus.PENDING

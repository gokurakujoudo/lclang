"""Tree workflow execution contracts."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import cast

import pytest

import lclang.workflow as wf
from lclang.error import LclStateError, LclValidationError, LclWorkflowError, WorkflowException
from lclang.lang import Frame, define_frame
from tests.workflow.execution_support import NumberArgs, NumberOutputs, execution_context


@dataclass
class ResourceArgs:
    """Arguments combining an external value and a local resource."""

    value: int
    resource: int


@pytest.mark.asyncio
async def test_nested_siblings_publish_outputs_and_scope_context_resources() -> None:
    """Children inherit context resources and see outputs from earlier siblings."""
    events: list[str] = []
    source = wf.define_variable[int]("source", "External source")
    resource = wf.define_variable[int]("resource")
    parent_value = wf.define_variable[int]("parent_value")
    child_value = wf.define_variable[int]("child_value")

    @asynccontextmanager
    async def use_resource(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> AsyncGenerator[NumberOutputs]:
        """Provide one task-local resource."""
        del context, status_mgr
        events.append("context-enter")
        try:
            yield NumberOutputs(args.value * 10)
        finally:
            events.append("context-exit")

    async def parent_action(
        context: wf.TaskContext,
        args: ResourceArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        """Combine external and task-local values."""
        del status_mgr
        events.append("parent")
        assert context.task_id_stack == [wf.TaskID("root")]
        return NumberOutputs(args.value + args.resource)

    async def child_action(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        """Publish a child result while inheriting the parent's context resource."""
        del status_mgr
        events.append("child")
        assert context.frame.has("resource") is True
        assert context.task_id_stack == [wf.TaskID("root"), wf.TaskID("child")]
        return NumberOutputs(args.value + 1)

    async def sibling_action(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        """Consume the earlier sibling's published output."""
        del context, status_mgr
        events.append("sibling")
        return NumberOutputs(args.value + 1)

    context_task = wf.define_context_task(
        "resource_context",
        "Provide resource",
        use_resource,
        NumberArgs(source.quote),
        NumberOutputs(resource.quote),
    )
    child = wf.define_task(
        "child",
        "First child",
        task_action=child_action,
        args_mapping=NumberArgs(parent_value.quote),
        outputs_mapping=NumberOutputs(child_value.quote),
    )
    sibling = wf.define_task(
        "sibling",
        "Second child",
        task_action=sibling_action,
        args_mapping=NumberArgs(child_value.quote),
    )
    root = wf.define_task(
        "root",
        "Root",
        task_action=parent_action,
        args_mapping=ResourceArgs(source.quote, resource.quote),
        outputs_mapping=NumberOutputs(parent_value.quote),
        context_tasks=[context_task],
        children=[child, sibling],
    )

    async with define_frame(preset={"source": 2}) as frame:
        result = await wf.define_workflow("Composite", root).execute(execution_context(frame))
        assert events == [
            "context-enter",
            "parent",
            "child",
            "sibling",
            "context-exit",
        ]
        assert await frame.get("parent_value") == 22
        assert await frame.get("child_value") == 23
        assert result.execution_frame is frame
        assert result.task_args[wf.TaskID("root")] == ResourceArgs(2, 20)
        assert result.task_outputs[wf.TaskID("sibling")] == NumberOutputs(24)
        assert result.execution_status.status is wf.ExecutionStatus.SUCCESS


@pytest.mark.asyncio
async def test_unhandled_action_error_records_failure_and_skips_full_branch() -> None:
    """Show the failing action and every skipped descendant."""
    source = wf.define_variable[int]("source")

    async def fail_action(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        """Raise one action failure."""
        del context, args, status_mgr
        raise ValueError("broken action")

    @asynccontextmanager
    async def skipped_context(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> AsyncGenerator[NumberOutputs]:
        """Define a context that must be materialized as skipped."""
        del context, status_mgr
        yield NumberOutputs(args.value)

    skipped = wf.define_context_task(
        "skipped_context", "Skipped context", skipped_context, NumberArgs(source.quote)
    )
    grandchild = wf.define_task("grandchild", "Grandchild")
    child = wf.define_task("child", "Child", context_tasks=[skipped], children=[grandchild])
    root = wf.define_task(
        "root",
        "Root",
        task_action=fail_action,
        args_mapping=NumberArgs(source.quote),
        children=[child],
    )
    async with define_frame(preset={"source": 1}) as frame:
        result = await wf.define_workflow("Rainy", root).execute(execution_context(frame))
        failure = await frame.get("__exception__")

    assert isinstance(failure, WorkflowException)
    assert isinstance(failure.exception, LclWorkflowError)
    assert isinstance(failure.exception.__cause__, ValueError)
    assert failure.error_task == wf.TaskID("root")
    assert result.execution_status.status is wf.ExecutionStatus.ERROR
    task = result.execution_status.sub_tasks[0]
    assert task.sub_tasks[0].task_name == "root$action"
    assert task.sub_tasks[0].status is wf.ExecutionStatus.ERROR
    assert task.sub_tasks[1].status is wf.ExecutionStatus.SKIPPED
    assert task.sub_tasks[1].sub_tasks[0].task_name == "skipped_context"
    assert task.sub_tasks[1].sub_tasks[0].status is wf.ExecutionStatus.SKIPPED
    assert task.sub_tasks[1].sub_tasks[1].status is wf.ExecutionStatus.SKIPPED
    assert wf.TaskID("root") in result.task_args
    assert wf.TaskID("root") not in result.task_outputs


@pytest.mark.asyncio
async def test_explicit_failure_creates_synthetic_exception_and_stops() -> None:
    """A status-only failure has a concrete exception and skips descendants."""
    source = wf.define_variable[int]("source")

    async def reject_action(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        """Set one expected failure status."""
        del context
        status_mgr.update(wf.ExecutionStatus.FAILURE, "rejected")
        return NumberOutputs(args.value)

    root = wf.define_task(
        "root",
        "Root",
        task_action=reject_action,
        args_mapping=NumberArgs(source.quote),
        children=[wf.define_task("child", "Skipped")],
    )
    async with define_frame(preset={"source": 4}) as frame:
        result = await wf.define_workflow("Rejected", root).execute(execution_context(frame))
        failure = await frame.get("__exception__")

    assert result.execution_status.status is wf.ExecutionStatus.FAILURE
    assert result.task_outputs[wf.TaskID("root")] == NumberOutputs(4)
    assert result.execution_status.sub_tasks[0].sub_tasks[1].status is wf.ExecutionStatus.SKIPPED
    assert isinstance(cast(WorkflowException, failure).exception, LclWorkflowError)


@pytest.mark.asyncio
async def test_invalid_execution_context_is_rejected_before_work_starts() -> None:
    """Validate execution metadata before the first task."""
    with pytest.raises(LclValidationError, match="execution context"):
        await wf.define_workflow("Workflow", wf.define_task("root", "Root")).execute(
            cast(wf.WorkflowExecutionContext, object())
        )


@pytest.mark.asyncio
async def test_corrupt_action_without_arguments_records_a_state_error() -> None:
    """Corrupt definitions retain their diagnostic on the borrowed Frame."""
    invalid = wf.TaskNode(
        wf.TaskID("invalid"),
        "Invalid",
        valid_action_for_corruption,
        None,
        None,
        (),
        (),
    )
    async with define_frame() as frame:
        result = await wf.Workflow("Workflow", invalid).execute(execution_context(frame))
        failure = cast(WorkflowException, await frame.get("__exception__"))
    assert isinstance(failure.exception, LclStateError)

    assert result.execution_status.status is wf.ExecutionStatus.ERROR


@pytest.mark.asyncio
async def test_structural_task_reports_its_frame_close_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An actionless task can still fail while releasing its Frame."""
    original_close = Frame.close

    async def selective_close(frame: Frame) -> None:
        if str(frame.frame_id) == "invalid":
            raise ValueError("close failed")
        await original_close(frame)

    monkeypatch.setattr(Frame, "close", selective_close)
    structural = wf.TaskNode(wf.TaskID("invalid"), "Invalid", None, None, None, (), ())
    async with define_frame() as frame:
        result = await wf.Workflow("Workflow", structural).execute(execution_context(frame))
        failure = cast(WorkflowException, await frame.get("__exception__"))
    assert (
        failure.exception.__cause__ is not None
        and str(failure.exception.__cause__) == "close failed"
    )
    assert result.execution_status.status is wf.ExecutionStatus.ERROR


async def valid_action_for_corruption(
    context: wf.TaskContext,
    args: NumberArgs,
    status_mgr: wf.ExecutionStatusManager,
) -> NumberOutputs:
    """Serve a manually corrupted TaskNode fixture."""
    del context, status_mgr
    return NumberOutputs(args.value)

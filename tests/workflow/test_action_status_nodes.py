"""Workflow actions keep their own status beneath their containing task."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import pytest

import lclang.workflow as wf
from lclang.error import WorkflowStatusStop
from lclang.lang import define_frame
from tests.workflow.call_support import Value, make_child
from tests.workflow.execution_support import echo, make_action_context


@pytest.mark.asyncio
async def test_action_has_own_status_node_and_callback_manager() -> None:
    """A clean action completes independently under its containing task."""
    observed: list[str] = []

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        observed.append(status_mgr.current.task_name)
        status_mgr.add_step("saved", "Saved", wf.ExecutionStatus.SUCCESS)
        return args

    task = wf.define_task("sync", "Synchronize", task_action=action, args_mapping=Value(1))
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    node = result.execution_status.sub_tasks[0]
    action_node = next(child for child in node.sub_tasks if child.task_name == "sync$action")
    assert observed == ["sync$action"]
    assert node.status is wf.ExecutionStatus.SUCCESS
    assert action_node.task_type is wf.ExecutionTaskType.TASK
    assert action_node.task_description == "Synchronize"
    assert action_node.status is wf.ExecutionStatus.SUCCESS
    assert (
        next(child for child in action_node.sub_tasks if child.task_name == "saved").status
        is wf.ExecutionStatus.SUCCESS
    )


@pytest.mark.asyncio
async def test_explicit_action_success_does_not_hide_later_declared_failure() -> None:
    """A task aggregates a later child failure separately from its action outcome."""

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        status_mgr.update(wf.ExecutionStatus.SUCCESS, "action completed")
        return args

    async def fail(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        status_mgr.update(wf.ExecutionStatus.FAILURE, "declined")
        return args

    child = wf.define_task("child", "Child", task_action=fail, args_mapping=Value(1))
    task = wf.define_task(
        "sync", "Synchronize", task_action=action, args_mapping=Value(1), children=[child]
    )
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    node = result.execution_status.sub_tasks[0]
    action_node = next(child for child in node.sub_tasks if child.task_name == "sync$action")
    assert result.execution_status.status is wf.ExecutionStatus.FAILURE
    assert node.status is wf.ExecutionStatus.FAILURE
    assert action_node.status is wf.ExecutionStatus.SUCCESS
    assert action_node.task_description == "action completed"
    assert (
        next(child for child in node.sub_tasks if child.task_name == "child").status
        is wf.ExecutionStatus.FAILURE
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [wf.ExecutionStatus.FAILURE, wf.ExecutionStatus.ERROR])
async def test_context_recovers_declared_child_after_parent_action_success(
    failure: wf.ExecutionStatus,
) -> None:
    """The recovery context covers the later child while retaining action success."""
    events: list[str] = []

    @asynccontextmanager
    async def recover(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> AsyncGenerator[Value]:
        try:
            yield args
        except WorkflowStatusStop as error:
            assert failure.value in str(error)
            events.append("handled")
            status_mgr.update(wf.ExecutionStatus.FAILURE_COVERED)
        finally:
            events.append("cleanup")

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        events.append("parent")
        status_mgr.update(wf.ExecutionStatus.SUCCESS, "action succeeded")
        return args

    async def fail(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        events.append("child")
        status_mgr.update(failure, "declined")
        return args

    async def sibling(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        events.append("sibling")
        return args

    child = wf.define_task("child", "Child", task_action=fail, args_mapping=Value(1))
    context_task = wf.define_context_task("recover", "Recover", recover, Value(1))
    parent = wf.define_task(
        "sync",
        "Synchronize",
        task_action=action,
        args_mapping=Value(1),
        context_tasks=[context_task],
        children=[child],
    )
    later = wf.define_task("later", "Later", task_action=sibling, args_mapping=Value(1))
    root = wf.define_task("root", "Root", children=[parent, later])
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", root).execute(make_action_context(frame))

    root_status = result.execution_status.sub_tasks[0]
    parent_status = next(child for child in root_status.sub_tasks if child.task_name == "sync")
    action_status = next(
        child for child in parent_status.sub_tasks if child.task_name == "sync$action"
    )
    assert events == ["parent", "child", "handled", "cleanup", "sibling"]
    assert result.execution_status.status is wf.ExecutionStatus.FAILURE_COVERED
    assert parent_status.status is wf.ExecutionStatus.FAILURE_COVERED
    assert (
        next(child for child in parent_status.sub_tasks if child.task_name == "recover").status
        is wf.ExecutionStatus.FAILURE_COVERED
    )
    assert action_status.status is wf.ExecutionStatus.SUCCESS
    assert action_status.task_description == "action succeeded"
    assert (
        next(child for child in parent_status.sub_tasks if child.task_name == "child").status
        is failure
    )
    assert (
        next(child for child in root_status.sub_tasks if child.task_name == "later").status
        is wf.ExecutionStatus.SUCCESS
    )


@pytest.mark.asyncio
async def test_context_exit_error_leaves_action_success_visible() -> None:
    """A later context cleanup failure does not overwrite a successful action node."""
    events: list[str] = []

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> AsyncGenerator[Value]:
        yield args
        events.append("cleanup")
        raise ValueError("exit failed")

    context_task = wf.define_context_task("scope", "Resource", scope, Value(1))
    task = wf.define_task(
        "sync", "Synchronize", task_action=echo, args_mapping=Value(1), context_tasks=[context_task]
    )
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    node = result.execution_status.sub_tasks[0]
    assert events == ["cleanup"]
    assert result.execution_status.status is wf.ExecutionStatus.ERROR
    assert node.status is wf.ExecutionStatus.ERROR
    assert (
        next(child for child in node.sub_tasks if child.task_name == "scope").status
        is wf.ExecutionStatus.ERROR
    )
    assert (
        next(child for child in node.sub_tasks if child.task_name == "sync$action").status
        is wf.ExecutionStatus.SUCCESS
    )


@pytest.mark.asyncio
async def test_action_explicitly_handles_dynamic_child_error() -> None:
    """A dynamic child error stays below the successful action which handled it."""

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        async with make_child(wf.ExecutionStatus.ERROR).execute_in_task(
            context, status_mgr, name="call", preset={"input": 3}
        ) as child_result:
            assert child_result.execution_status.status is wf.ExecutionStatus.ERROR
        status_mgr.update(wf.ExecutionStatus.SUCCESS, "handled")
        return args

    task = wf.define_task("sync", "Synchronize", task_action=action, args_mapping=Value(1))
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    node = result.execution_status.sub_tasks[0]
    action_node = next(child for child in node.sub_tasks if child.task_name == "sync$action")
    assert result.execution_status.status is wf.ExecutionStatus.SUCCESS
    assert action_node.status is wf.ExecutionStatus.SUCCESS
    assert action_node.task_description == "handled"
    assert (
        next(child for child in action_node.sub_tasks if child.task_name == "call").status
        is wf.ExecutionStatus.ERROR
    )


@pytest.mark.asyncio
async def test_explicit_action_success_precedes_dynamic_child_error() -> None:
    """An explicit action result remains authoritative over a later dynamic child result."""
    events: list[str] = []

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        status_mgr.update(wf.ExecutionStatus.SUCCESS, "accepted")
        async with make_child(wf.ExecutionStatus.ERROR).execute_in_task(
            context, status_mgr, name="call", preset={"input": 3}
        ) as child_result:
            assert child_result.execution_status.status is wf.ExecutionStatus.ERROR
        return args

    async def after(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        events.append("after")
        return args

    child = wf.define_task("after", "After", task_action=after, args_mapping=Value(1))
    task = wf.define_task(
        "sync", "Synchronize", task_action=action, args_mapping=Value(1), children=[child]
    )
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    node = result.execution_status.sub_tasks[0]
    action_node = next(child for child in node.sub_tasks if child.task_name == "sync$action")
    assert events == ["after"]
    assert result.execution_status.status is wf.ExecutionStatus.SUCCESS
    assert node.status is wf.ExecutionStatus.SUCCESS
    assert action_node.status is wf.ExecutionStatus.SUCCESS
    assert action_node.task_description == "accepted"
    assert (
        next(child for child in action_node.sub_tasks if child.task_name == "call").status
        is wf.ExecutionStatus.ERROR
    )
    assert (
        next(child for child in node.sub_tasks if child.task_name == "after").status
        is wf.ExecutionStatus.SUCCESS
    )


@pytest.mark.asyncio
async def test_context_enter_failure_marks_unstarted_action_skipped() -> None:
    """Failure before an action enters keeps its skipped action node in the tree."""

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> AsyncGenerator[Value]:
        if args.value:
            raise ValueError("enter failed")
        yield args

    context_task = wf.define_context_task("scope", "Resource", scope, Value(1))
    task = wf.define_task(
        "sync", "Synchronize", task_action=echo, args_mapping=Value(1), context_tasks=[context_task]
    )
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    node = result.execution_status.sub_tasks[0]
    assert result.execution_status.status is wf.ExecutionStatus.ERROR
    assert (
        next(child for child in node.sub_tasks if child.task_name == "scope").status
        is wf.ExecutionStatus.ERROR
    )
    assert (
        next(child for child in node.sub_tasks if child.task_name == "sync$action").status
        is wf.ExecutionStatus.SKIPPED
    )


@pytest.mark.asyncio
async def test_skipped_task_retains_skipped_action_node() -> None:
    """A task skipped after an earlier failure retains its unstarted action."""

    async def fail(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        status_mgr.update(wf.ExecutionStatus.FAILURE)
        return args

    failed = wf.define_task("failed", "Failed", task_action=fail, args_mapping=Value(1))
    skipped = wf.define_task("sync", "Synchronize", task_action=echo, args_mapping=Value(1))
    root = wf.define_task("root", "Root", children=[failed, skipped])
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", root).execute(make_action_context(frame))

    node = next(
        child
        for child in result.execution_status.sub_tasks[0].sub_tasks
        if child.task_name == "sync"
    )
    assert result.execution_status.status is wf.ExecutionStatus.FAILURE
    assert node.status is wf.ExecutionStatus.SKIPPED
    assert (
        next(child for child in node.sub_tasks if child.task_name == "sync$action").status
        is wf.ExecutionStatus.SKIPPED
    )


@pytest.mark.asyncio
async def test_unfinished_action_step_stops_before_declared_child() -> None:
    """A still-running action step becomes failure before any declared child starts."""
    events: list[str] = []

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        status_mgr.add_step("unfinished", "Started")
        return args

    async def after(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        events.append("after")
        return args

    child = wf.define_task("after", "After", task_action=after, args_mapping=Value(1))
    task = wf.define_task(
        "sync", "Synchronize", task_action=action, args_mapping=Value(1), children=[child]
    )
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    node = result.execution_status.sub_tasks[0]
    action_node = next(child for child in node.sub_tasks if child.task_name == "sync$action")
    step = next(child for child in action_node.sub_tasks if child.task_name == "unfinished")
    assert not events
    assert result.execution_status.status is wf.ExecutionStatus.FAILURE
    assert action_node.status is wf.ExecutionStatus.FAILURE
    assert step.status is wf.ExecutionStatus.FAILURE
    assert step.task_description == "Started (did not finish)"
    assert (
        next(child for child in node.sub_tasks if child.task_name == "after").status
        is wf.ExecutionStatus.SKIPPED
    )

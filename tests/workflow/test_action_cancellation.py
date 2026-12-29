"""Cancellation preserves completed action statuses and marks unfinished scopes."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import pytest

import lclang.workflow as wf
from lclang.lang import define_frame
from tests.workflow.call_support import Value
from tests.workflow.execution_support import echo, make_action_context
from tests.workflow.status_support import record_sub_tasks


@pytest.mark.asyncio
async def test_cancelled_action_marks_unfinished_failure_and_propagates_identity() -> None:
    """Cancellation stays native while the unfinished action is finalized as failure."""
    cancelled = asyncio.CancelledError("cancel action")
    captured: list[wf.ExecutionStatusTree] = []

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        captured.append(status_mgr.current)
        raise cancelled

    task = wf.define_task("sync", "Synchronize", task_action=action, args_mapping=Value(1))
    async with define_frame() as frame:
        with pytest.raises(asyncio.CancelledError) as caught:
            await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    assert caught.value is cancelled
    assert len(captured) == 1
    assert captured[0].task_name == "sync$action"
    assert captured[0].status is wf.ExecutionStatus.FAILURE
    assert "did not finish" in captured[0].task_description


@pytest.mark.asyncio
async def test_cancelled_context_enter_keeps_unstarted_action_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancellation while entering a context never starts its task action."""
    cancelled = asyncio.CancelledError("cancel enter")
    captured = record_sub_tasks(monkeypatch)

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> AsyncGenerator[Value]:
        if args.value:
            raise cancelled
        yield args

    context_task = wf.define_context_task("scope", "Resource", scope, Value(1))
    task = wf.define_task(
        "sync", "Synchronize", task_action=echo, args_mapping=Value(1), context_tasks=[context_task]
    )
    async with define_frame() as frame:
        with pytest.raises(asyncio.CancelledError) as caught:
            await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    assert caught.value is cancelled
    status_by_name = {node.task_name: node.status for node in captured}
    assert status_by_name["scope"] is wf.ExecutionStatus.FAILURE
    assert status_by_name["sync$action"] is wf.ExecutionStatus.SKIPPED


@pytest.mark.asyncio
async def test_cancellation_after_action_completion_preserves_action_success() -> None:
    """A cancelled context exit does not rewrite an already completed action."""
    cancelled = asyncio.CancelledError("cancel exit")
    captured: list[wf.ExecutionStatusTree] = []

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> AsyncGenerator[Value]:
        yield args
        raise cancelled

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        captured.append(status_mgr.current)
        return args

    context_task = wf.define_context_task("scope", "Resource", scope, Value(1))
    task = wf.define_task(
        "sync",
        "Synchronize",
        task_action=action,
        args_mapping=Value(1),
        context_tasks=[context_task],
    )
    async with define_frame() as frame:
        with pytest.raises(asyncio.CancelledError) as caught:
            await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    assert caught.value is cancelled
    assert len(captured) == 1
    assert captured[0].task_name == "sync$action"
    assert captured[0].status is wf.ExecutionStatus.SUCCESS


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_kind", ["step", "manager"])
async def test_cancelled_nested_status_scope_is_unfinished_failure(
    scope_kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancellation of a nested scope remains cancellation, with unfinished statuses."""
    cancelled = asyncio.CancelledError("cancel nested scope")
    nodes = record_sub_tasks(monkeypatch)

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        if scope_kind == "step":
            step = status_mgr.add_step("nested", "Nested")
            nodes.append(step.current)
            with step:
                raise cancelled
        else:
            with status_mgr.add_sub_task("nested", "Nested"):
                raise cancelled

    task = wf.define_task("sync", "Synchronize", task_action=action, args_mapping=Value(1))
    async with define_frame() as frame:
        with pytest.raises(asyncio.CancelledError) as caught:
            await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    assert caught.value is cancelled
    captured = {node.task_name: node for node in nodes}
    for name in ("sync", "sync$action", "nested"):
        assert captured[name].status is wf.ExecutionStatus.FAILURE
        assert "did not finish" in captured[name].task_description


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_kind", ["action", "step", "manager"])
async def test_cancellation_preserves_explicit_error_in_active_scope(scope_kind: str) -> None:
    """A cancellation does not downgrade an error already set by active work."""
    cancelled = asyncio.CancelledError("cancel after error")
    captured: list[wf.ExecutionStatusTree] = []

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        if scope_kind == "action":
            status_mgr.update(wf.ExecutionStatus.ERROR, "known error")
            captured.append(status_mgr.current)
            raise cancelled
        if scope_kind == "step":
            with status_mgr.add_step("nested", "Nested") as step:
                step.update("known error", wf.ExecutionStatus.ERROR)
                captured.append(step.current)
                raise cancelled
        with status_mgr.add_sub_task("nested", "Nested") as nested:
            nested.update(wf.ExecutionStatus.ERROR, "known error")
            captured.append(nested.current)
            raise cancelled

    task = wf.define_task("sync", "Synchronize", task_action=action, args_mapping=Value(1))
    async with define_frame() as frame:
        with pytest.raises(asyncio.CancelledError) as caught:
            await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    assert caught.value is cancelled
    assert len(captured) == 1
    assert captured[0].status is wf.ExecutionStatus.ERROR
    assert captured[0].task_description == "known error"


def test_status_recorder_keeps_same_named_siblings_and_restores_the_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retain one live status per creation even when siblings have identical labels."""
    manager = wf.ExecutionStatusManager("parent")
    original = wf.ExecutionStatusManager.add_sub_task
    with monkeypatch.context() as local:
        nodes = record_sub_tasks(local)
        first = manager.add_sub_task("same", "First")
        second = manager.add_sub_task("same", "Second")
        assert len(nodes) == len(manager.current.sub_tasks) == 2
        assert nodes[0] is first.current
        assert nodes[1] is second.current
        first.update(wf.ExecutionStatus.SUCCESS)
        second.update(wf.ExecutionStatus.ERROR)
        assert [node.status for node in nodes] == [
            wf.ExecutionStatus.SUCCESS,
            wf.ExecutionStatus.ERROR,
        ]
    assert wf.ExecutionStatusManager.add_sub_task is original
    manager.add_sub_task("other", "Later")
    assert len(nodes) == 2

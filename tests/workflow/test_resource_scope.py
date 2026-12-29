"""Inherited workflow context resources and complete exceptional cleanup."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import cast

import pytest

import lclang.workflow as wf
from lclang.error import LclError, LclErrorGroup, WorkflowErrorCode, WorkflowException
from lclang.lang import Frame, define_frame


@dataclass
class Value:
    """One mapped resource or result."""

    value: int


def execution_context(frame: Frame) -> wf.WorkflowExecutionContext:
    """Supply deterministic metadata with verbose in-memory logs."""
    return wf.WorkflowExecutionContext(
        False,
        date(2026, 9, 22),
        True,
        logging.getLogger("resource-scope"),
        frame,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "enter", "exit"])
async def test_context_logs_one_completion_and_only_entered_outputs(
    outcome: str, caplog: pytest.LogCaptureFixture
) -> None:
    """A None resource still has an exit phase and an output record."""

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> AsyncGenerator[None]:
        if outcome == "enter":
            raise OSError("entry")
        yield None
        if outcome == "exit":
            raise OSError("exit")

    task = wf.define_task(
        "root", "Root", context_tasks=[wf.define_context_task("scope", "Scope", scope, Value(1))]
    )
    with caplog.at_level(logging.DEBUG, logger="resource-scope"):
        async with define_frame() as frame:
            result = await wf.define_workflow("Lifecycle", task).execute(execution_context(frame))
    branch = "[root.scope]"
    completed = [
        line for line in caplog.messages if line.startswith(f"Workflow task completed: {branch}")
    ]
    assert len(completed) == 1
    assert "enter_ms=" in completed[0]
    assert ("exit_ms=" in completed[0]) is (outcome != "enter")
    outputs = [line for line in caplog.messages if line.startswith(f"outputs mapping: {branch}")]
    assert len(outputs) == (0 if outcome == "enter" else 1)
    if outputs:
        assert "NoneType" in outputs[0]
        assert caplog.messages.index(completed[0]) < caplog.messages.index(outputs[0])
    status = wf.ExecutionStatus.SUCCESS if outcome == "success" else wf.ExecutionStatus.ERROR
    assert result.execution_status.status is status


@pytest.mark.asyncio
@pytest.mark.parametrize("outside", [False, True])
async def test_resources_follow_subtree_scope_and_cli_visibility(
    outside: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Descendants inherit masked resources; outside siblings retain external values."""
    resource = wf.define_variable[int]("resource")
    published = wf.define_variable[int]("published")
    observed: list[int] = []
    events: list[str] = []

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext,
        args: Value,
        status_mgr: wf.ExecutionStatusManager,
    ) -> AsyncGenerator[Value]:
        events.append("enter")
        context.frame.mixin({"resource!": args.value})
        try:
            yield args
        finally:
            events.append("exit")

    async def action(
        context: wf.TaskContext,
        args: Value,
        status_mgr: wf.ExecutionStatusManager,
    ) -> Value:
        observed.append(args.value)
        events.append(str(context.task_node.task_id))
        return args

    leaf = wf.define_task(
        "leaf",
        "Leaf",
        task_action=action,
        args_mapping=Value(resource.quote),
        outputs_mapping=Value(published.quote),
    )
    branch = wf.define_task(
        "branch",
        "Branch",
        children=[
            wf.define_task(
                "middle",
                "Middle",
                children=[leaf],
            )
        ],
        context_tasks=[
            wf.define_context_task(
                "scope",
                "Resource",
                scope,
                Value(314159),
                Value(resource.quote),
            )
        ],
    )
    siblings = [branch]
    if outside:
        siblings.append(
            wf.define_task(
                "outside", "Outside", task_action=action, args_mapping=Value(resource.quote)
            )
        )
    workflow = wf.define_workflow("Resources", wf.define_task("root", "Root", children=siblings))
    assert [item.name for item in workflow.to_cli("run", "Run").parameter_docs] == (
        ["resource"] if outside else []
    )
    async with define_frame(preset={"resource": 9}) as frame:
        with caplog.at_level(logging.DEBUG, logger="resource-scope"):
            result = await workflow.execute(execution_context(frame))
        assert result.execution_status.status is wf.ExecutionStatus.SUCCESS
        assert await frame.get("resource") == 9
        assert await frame.get("published") == 314159
    assert observed == ([314159, 9] if outside else [314159])
    assert events[:3] == ["enter", "leaf", "exit"]
    args_log = next(
        message
        for message in caplog.messages
        if message.startswith(
            "args mapping: [root.branch.middle.leaf]",
        )
    )
    assert "*masked*" in args_log and "314159" not in args_log


def exception_leaves(error: BaseException) -> list[BaseException]:
    """Flatten grouped failures while retaining their original instances."""
    if isinstance(error, BaseExceptionGroup):
        return [
            leaf
            for child in cast(BaseExceptionGroup[BaseException], error).exceptions
            for leaf in exception_leaves(child)
        ]
    return [
        error.__cause__ if isinstance(error, LclError) and error.__cause__ is not None else error
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_business_and_multiple_cleanup_failures_are_retained(
    cancel: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """Ordinary errors group; cancellation propagates with all cleanup causes."""
    events: list[int] = []
    business = asyncio.CancelledError("cancel") if cancel else ValueError("business")
    failures = [RuntimeError("outer"), RuntimeError("inner")]

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext,
        args: Value,
        status_mgr: wf.ExecutionStatusManager,
    ) -> AsyncGenerator[Value]:
        try:
            yield args
        finally:
            events.append(args.value)
            raise failures[args.value]

    async def fail(
        context: wf.TaskContext,
        args: Value,
        status_mgr: wf.ExecutionStatusManager,
    ) -> Value:
        raise business

    root = wf.define_task(
        "root",
        "Root",
        task_action=fail,
        args_mapping=Value(0),
        context_tasks=[
            wf.define_context_task("outer", "Outer", scope, Value(0)),
            wf.define_context_task("inner", "Inner", scope, Value(1)),
        ],
    )
    async with define_frame() as frame:
        workflow = wf.define_workflow("Failures", root)
        if cancel:
            with pytest.raises(asyncio.CancelledError) as caught:
                await workflow.execute(execution_context(frame))
            assert caught.value is business
            assert caught.value.__cause__ is not None
            assert set(exception_leaves(caught.value.__cause__)) == set(failures)
        else:
            result = await workflow.execute(execution_context(frame))
            assert result.execution_status.status is wf.ExecutionStatus.ERROR
            failure = cast(WorkflowException, await frame.get("__exception__"))
            assert set(exception_leaves(failure.exception)) == {business, *failures}
    assert events == [1, 0]
    assert logged_causes(caplog) == ([] if cancel else [business]) + list(reversed(failures))
    if not cancel:
        messages = [record.getMessage() for record in caplog.records if record.exc_info]
        assert sum("ValueError: business" in message for message in messages) == 1


def logged_causes(caplog: pytest.LogCaptureFixture) -> list[BaseException | None]:
    """Read the cause reported at each failing boundary in event order."""
    return [
        record.exc_info[1].__cause__
        for record in caplog.records
        if record.name == "resource-scope" and record.exc_info and record.exc_info[1] is not None
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "error", "cancel"])
async def test_exit_truth_test_belongs_to_context_cleanup(
    outcome: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Only ordinary failures require a truth test, and its failure joins the action error."""
    business = ValueError("business")
    cancellation = asyncio.CancelledError("stop")
    cleanup = RuntimeError("suppression test")
    events: list[str] = []

    class Scope:
        async def __aenter__(self) -> Value:
            return Value(1)

        async def __aexit__(self, *details: object) -> object:
            events.append("exit")
            return self

        def __bool__(self) -> bool:
            events.append("truth")
            raise cleanup

    def scope(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> AbstractAsyncContextManager[Value]:
        return cast(AbstractAsyncContextManager[Value], Scope())

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        if outcome == "error":
            raise business
        if outcome == "cancel":
            raise cancellation
        return args

    root = wf.define_task(
        "root",
        "Root",
        task_action=action,
        args_mapping=Value(1),
        context_tasks=[wf.define_context_task("scope", "Scope", scope, Value(1))],
    )
    workflow = wf.define_workflow("Suppression", root)
    async with define_frame() as frame:
        if outcome == "cancel":
            with pytest.raises(asyncio.CancelledError) as caught:
                await workflow.execute(execution_context(frame))
            assert caught.value is cancellation and cancellation.__cause__ is None
        else:
            result = await workflow.execute(execution_context(frame))
            expected = (
                wf.ExecutionStatus.ERROR if outcome == "error" else wf.ExecutionStatus.SUCCESS
            )
            assert result.execution_status.status is expected
            (task,) = result.execution_status.sub_tasks
            assert task.status is expected
            assert [child.status for child in task.sub_tasks] == [expected, expected]
        if outcome == "error":
            failure = await frame.get("__exception__")
            assert isinstance(failure, WorkflowException) and failure.error_task == "scope"
            assert isinstance(failure.exception, LclErrorGroup)
            assert failure.exception.code == WorkflowErrorCode.E35_COMPOSITE_FAILURE
            first, second = failure.exception.exceptions
            assert first.__cause__ is business and second.__cause__ is cleanup
            assert isinstance(second, LclError)
            assert second.code == WorkflowErrorCode.E32_CONTEXT_EXIT_FAILURE
            assert logged_causes(caplog) == [business, cleanup]
            assert events == ["exit", "truth"]
        else:
            assert not frame.has("__exception__")
            assert not logged_causes(caplog)
            assert events == ["exit"]


@pytest.mark.asyncio
@pytest.mark.parametrize("pending_kind", ["ordinary", "cancel", "none"])
async def test_task_frame_close_keeps_prior_failure(
    pending_kind: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A Frame close failure cannot replace an action failure or cancellation."""
    prior: Exception | asyncio.CancelledError | None = (
        ValueError("action")
        if pending_kind == "ordinary"
        else asyncio.CancelledError() if pending_kind == "cancel" else None
    )
    cleanup = RuntimeError("frame close")
    original = Frame.close

    async def close(frame: Frame) -> None:
        await original(frame)
        if str(frame.frame_id) == "root":
            raise cleanup

    async def action(
        context: wf.TaskContext,
        args: Value,
        status_mgr: wf.ExecutionStatusManager,
    ) -> Value:
        if prior is not None:
            raise prior
        return args

    monkeypatch.setattr(Frame, "close", close)
    workflow = wf.define_workflow(
        "Close",
        wf.define_task(
            "root",
            "Root",
            task_action=action,
            args_mapping=Value(1),
        ),
    )
    async with define_frame() as frame:
        if pending_kind == "cancel":
            with pytest.raises(asyncio.CancelledError) as caught:
                await workflow.execute(execution_context(frame))
            assert (
                caught.value is prior
                and caught.value.__cause__ is not None
                and caught.value.__cause__.__cause__ is cleanup
            )
        else:
            result = await workflow.execute(execution_context(frame))
            assert result.execution_status.status is wf.ExecutionStatus.ERROR
            failure = cast(WorkflowException, await frame.get("__exception__"))
            assert set(exception_leaves(failure.exception)) == (
                {prior, cleanup} if prior is not None else {cleanup}
            )
    assert logged_causes(caplog) == ([prior, cleanup] if pending_kind == "ordinary" else [cleanup])


@pytest.mark.asyncio
@pytest.mark.parametrize("during", ["enter", "exit", "close"])
async def test_cancellation_at_lifecycle_boundaries_unwinds_outer_resources(
    during: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Process control at each lifecycle boundary remains visible to the caller."""
    exited: list[str] = []
    cancellation = asyncio.CancelledError("lifecycle")
    ordinary = ValueError("business")
    original = Frame.close

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext,
        args: Value,
        status_mgr: wf.ExecutionStatusManager,
    ) -> AsyncGenerator[Value]:
        if args.value == 1 and during == "enter":
            raise cancellation
        try:
            yield args
        finally:
            exited.append(str(args.value))
            if args.value == 1 and during == "exit":
                raise cancellation

    async def close(frame: Frame) -> None:
        await original(frame)
        if str(frame.frame_id) == "root" and during == "close":
            raise cancellation

    async def fail(
        context: wf.TaskContext,
        args: Value,
        status_mgr: wf.ExecutionStatusManager,
    ) -> Value:
        raise ordinary

    monkeypatch.setattr(Frame, "close", close)
    task = wf.define_task(
        "root",
        "Root",
        task_action=fail,
        args_mapping=Value(0),
        context_tasks=[
            wf.define_context_task("outer", "Outer", scope, Value(0)),
            wf.define_context_task("inner", "Inner", scope, Value(1)),
        ],
    )
    async with define_frame() as frame:
        with pytest.raises(asyncio.CancelledError) as caught:
            await wf.define_workflow("Cancel", task).execute(execution_context(frame))
    assert caught.value is cancellation
    assert exited == (["0"] if during == "enter" else ["1", "0"])
    if during != "enter":
        assert cancellation.__cause__ is not None and cancellation.__cause__.__cause__ is ordinary


@pytest.mark.asyncio
async def test_reraised_original_failure_is_not_duplicated() -> None:
    """A reraised native failure is wrapped once without duplicate group members."""
    from lclang.error.failure_aggregation import combine_failures

    error = ValueError("original")
    wrapped = combine_failures(error, error)
    assert isinstance(wrapped, LclError) and wrapped.__cause__ is error
    assert combine_failures(wrapped, wrapped) is wrapped

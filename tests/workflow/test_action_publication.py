"""Mapping and publication failures on the action that produced a value."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import pytest

import lclang.workflow as wf
from lclang.error import LclValidationError, LclWorkflowError, WorkflowException
from lclang.lang import define_frame
from tests.workflow.call_support import Value
from tests.workflow.execution_support import (
    NumberArgs,
    NumberOutputs,
    execution_context,
    make_action_context,
)


@dataclass
class DoubleOutputs:
    """Two output fields used for duplicate-publication failures."""

    first: int
    second: int


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["wrong", "duplicate"])
async def test_invalid_result_or_duplicate_publication_keeps_arguments(outcome: str) -> None:
    """Runtime output contracts become task errors with retained arguments."""
    source = wf.define_variable[int]("source")
    target = wf.define_variable[int]("target")

    async def wrong_output(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> NumberOutputs:
        del context, args, status_mgr
        return cast(NumberOutputs, 1)

    async def duplicate_output(
        context: wf.TaskContext,
        args: NumberArgs,
        status_mgr: wf.ExecutionStatusManager,
    ) -> DoubleOutputs:
        del context, status_mgr
        return DoubleOutputs(args.value, args.value + 1)

    task = (
        wf.define_task(
            "wrong",
            "Wrong",
            task_action=wrong_output,
            args_mapping=NumberArgs(source.quote),
        )
        if outcome == "wrong"
        else wf.define_task(
            "duplicate",
            "Duplicate",
            task_action=duplicate_output,
            args_mapping=NumberArgs(source.quote),
            outputs_mapping=DoubleOutputs(target.quote, target.quote),
        )
    )
    async with define_frame(preset={"source": 1}) as frame:
        result = await wf.define_workflow("Workflow", task).execute(execution_context(frame))
        failure = cast(WorkflowException, await frame.get("__exception__"))
    assert isinstance(failure.exception, LclValidationError)
    assert result.execution_status.status is wf.ExecutionStatus.ERROR
    assert result.task_args[task.task_id] == NumberArgs(1)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["input", "output"])
async def test_mapping_failure_is_recorded_on_action(stage: str) -> None:
    """Input and output mapping errors fail the action and its task."""
    invoked: list[str] = []

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> DoubleOutputs:
        invoked.append("action")
        return DoubleOutputs(args.value, args.value + 1)

    missing = wf.define_variable[int]("missing")
    target = wf.define_variable[int]("target")
    task = wf.define_task(
        "sync",
        "Synchronize",
        task_action=action,
        args_mapping=Value(missing.quote) if stage == "input" else Value(1),
        outputs_mapping=DoubleOutputs(target.quote, target.quote) if stage == "output" else None,
    )
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))

    node = result.execution_status.sub_tasks[0]
    assert invoked == ([] if stage == "input" else ["action"])
    assert result.execution_status.status is wf.ExecutionStatus.ERROR
    assert node.status is wf.ExecutionStatus.ERROR
    assert (
        next(child for child in node.sub_tasks if child.task_name == "sync$action").status
        is wf.ExecutionStatus.ERROR
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["input", "output"])
async def test_native_mapping_failure_preserves_code_and_cause(
    stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Native mapping failures retain their classified code and original cause."""
    original = OSError(f"{stage} mapping failed")
    invoked: list[str] = []

    async def fail_mapping(*args: object, **kwargs: object) -> None:
        raise original

    operation = "materialize_args" if stage == "input" else "mapped_outputs"
    monkeypatch.setattr(f"lclang.workflow.task_execution.{operation}", fail_mapping)

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        invoked.append("action")
        return args

    task = wf.define_task("sync", "Synchronize", task_action=action, args_mapping=Value(1))
    async with define_frame() as frame:
        result = await wf.define_workflow("Workflow", task).execute(make_action_context(frame))
        failure = await frame.get("__exception__")

    node = result.execution_status.sub_tasks[0]
    assert invoked == ([] if stage == "input" else ["action"])
    assert result.execution_status.status is wf.ExecutionStatus.ERROR
    assert node.status is wf.ExecutionStatus.ERROR
    assert (
        next(child for child in node.sub_tasks if child.task_name == "sync$action").status
        is wf.ExecutionStatus.ERROR
    )
    assert isinstance(failure, WorkflowException)
    assert isinstance(failure.exception, LclWorkflowError)
    assert failure.exception.code == "LCL522811"
    assert failure.exception.__cause__ is original

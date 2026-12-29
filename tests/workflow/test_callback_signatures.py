"""Workflow declarations validate the positional calls the runner actually makes."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, cast

import pytest

import lclang.workflow as wf
from lclang.error import LclValidationError
from lclang.lang import define_frame
from tests.workflow.default_support import Value, echo, execution_context


@pytest.mark.asyncio
async def test_bound_methods_and_plain_functions_accept_the_same_arguments() -> None:
    """The receiver is already bound, and the remaining arguments can be positional-only."""
    events: list[str] = []

    class Callbacks:
        @asynccontextmanager
        async def scope(
            self, context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager, /
        ) -> AsyncGenerator[Value]:
            events.append("enter")
            yield args
            events.append("exit")

        async def action(
            self, context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager, /
        ) -> Value:
            events.append("action")
            return await echo(context, args, status_mgr)

    callbacks = Callbacks()
    scope = wf.define_context_task("scope", "Scope", callbacks.scope, Value(1))
    child = wf.define_task("plain", "Plain", task_action=echo, args_mapping=Value(42))
    task = wf.define_task(
        "bound",
        "Bound",
        task_action=callbacks.action,
        args_mapping=Value(42),
        context_tasks=[scope],
        children=[child],
    )
    assert not events
    async with define_frame() as frame:
        result = await wf.define_workflow("Methods", task).execute(execution_context(frame))
    assert result.execution_status.status is wf.ExecutionStatus.SUCCESS
    assert result.task_outputs == {"bound": Value(42), "plain": Value(42)}
    assert events == ["enter", "action", "exit"]


def test_actions_reject_incompatible_parameter_kinds_names_and_defaults() -> None:
    """Parameter names alone cannot guarantee a valid three-argument positional call."""

    async def keyword_only(
        *, context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        raise AssertionError("unexpected invocation")

    async def variadic(
        context: wf.TaskContext, args: Value, *status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        raise AssertionError("unexpected invocation")

    async def renamed(
        context: wf.TaskContext, data: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        raise AssertionError("unexpected invocation")

    async def defaulted(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager | None = None
    ) -> Value:
        raise AssertionError("unexpected invocation")

    for callback, reason in (
        (keyword_only, "positional"),
        (variadic, "variadic"),
        (renamed, "context, args, status_mgr"),
        (defaulted, "default"),
    ):
        with pytest.raises(LclValidationError, match=reason) as caught:
            wf.define_task("bad", "Bad", task_action=cast(Any, callback), args_mapping=Value())
        assert caught.value.code == "LCL511112"


def test_context_factory_rejects_keyword_only_status_manager() -> None:
    """A context factory also receives its third argument by position."""

    @asynccontextmanager
    async def scope(
        context: wf.TaskContext, args: Value, *, status_mgr: wf.ExecutionStatusManager
    ) -> AsyncGenerator[Value]:
        yield args

    with pytest.raises(LclValidationError, match="positional") as caught:
        wf.define_context_task("bad", "Bad", cast(Any, scope), Value())
    assert caught.value.code == "LCL511112"


def test_action_return_annotation_must_match_the_output_mapping() -> None:
    """A different dataclass cannot satisfy a field mapping for Value."""

    @dataclass
    class OtherResult:
        value: int

    with pytest.raises(LclValidationError, match="output annotations") as caught:
        wf.define_task(
            "bad",
            "Bad",
            task_action=echo,
            args_mapping=Value(),
            outputs_mapping=cast(Any, OtherResult(1)),
        )
    assert caught.value.code == "LCL511122"

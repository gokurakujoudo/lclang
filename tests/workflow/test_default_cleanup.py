"""Workflow setup and cleanup failures belong to the run, even after task success."""

import asyncio

import pytest

import lclang.workflow as wf
from lclang.error import (
    LclError,
    LclErrorGroup,
    RuntimeErrorCode,
    WorkflowErrorCode,
    WorkflowException,
)
from lclang.lang import define_frame
from tests.lang.runtime.frame.lifecycle_support import SyncResource
from tests.workflow.default_support import Value, execution_context, workflow_for


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "target",
    ["lclang.workflow.variable_default.create_default_frame", "lclang.lang.Frame.derive"],
)
async def test_setup_error_is_recorded(target: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure before the first task cannot produce an empty successful run."""
    setup = OSError("setting up defaults")

    def fail_setup(*args: object, **kwargs: object) -> None:
        raise setup

    workflow = workflow_for(wf.define_variable[object]("value", default=1))
    async with define_frame() as frame:
        monkeypatch.setattr(target, fail_setup)
        result = await workflow.execute(execution_context(frame))
        assert result.execution_status.status is wf.ExecutionStatus.ERROR
        assert not result.task_args and not result.task_outputs
        failure = await frame.get("__exception__")
        assert isinstance(failure, WorkflowException)
        assert failure.error_task == "root"
        assert failure.exception.__cause__ is setup


@pytest.mark.asyncio
async def test_default_close_cancellation_propagates() -> None:
    """A control signal raised by cleanup must not be reported as a successful result."""
    cancellation = asyncio.CancelledError("closing defaults")

    class Resource:
        def close(self) -> None:
            raise cancellation

    workflow = workflow_for(wf.define_variable[object]("value", default_factory=Resource))
    async with define_frame() as frame:
        with pytest.raises(asyncio.CancelledError) as caught:
            await workflow.execute(execution_context(frame))
        assert caught.value is cancellation
        assert not frame.has("__exception__")


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "error", "cancel"])
async def test_default_cleanup_preserves_task_outcome(
    outcome: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Keep completed outputs, combine ordinary failures once, and preserve cancellation."""
    business = ValueError("action")
    cancellation = asyncio.CancelledError("interrupted")
    cleanup = OSError("releasing defaults")
    resource = SyncResource("value", [], cleanup)
    variable = wf.define_variable[object]("value", default_factory=lambda: resource)
    published = wf.define_variable[object]("published")

    async def action(
        context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
    ) -> Value:
        assert args.value is resource and not resource.calls
        if outcome == "error":
            raise business
        if outcome == "cancel":
            raise cancellation
        return Value("done")

    child = wf.define_task(
        "child",
        "Child",
        task_action=action,
        args_mapping=Value(variable.quote),
        outputs_mapping=Value(published.quote),
    )
    workflow = wf.define_workflow("Defaults", wf.define_task("root", "Root", children=[child]))
    async with define_frame() as frame:
        if outcome == "cancel":
            with pytest.raises(asyncio.CancelledError) as caught:
                await workflow.execute(execution_context(frame))
            assert caught.value is cancellation
            assert cancellation.__cause__ is not None
            assert cancellation.__cause__.__cause__ is cleanup
        else:
            result = await workflow.execute(execution_context(frame))
            assert result.execution_status.status is wf.ExecutionStatus.ERROR
            if outcome == "success":
                root = result.execution_status.sub_tasks[0]
                assert root.status is wf.ExecutionStatus.SUCCESS
                assert root.sub_tasks[0].status is wf.ExecutionStatus.SUCCESS
                assert result.task_outputs[wf.TaskID("child")] == Value("done")
                assert await frame.get("published") == "done"
        failure = await frame.get("__exception__", fallback=None)
        assert isinstance(failure, WorkflowException)
        assert failure.error_task == "root"
        logged = [
            record.exc_info[1]
            for record in caplog.records
            if record.exc_info and record.name == "defaults"
        ]
        if outcome == "error":
            assert isinstance(failure.exception, LclErrorGroup)
            assert failure.exception.code == WorkflowErrorCode.E35_COMPOSITE_FAILURE
            action_error, close_error = failure.exception.exceptions
            assert isinstance(action_error, LclError)
            assert action_error.code == WorkflowErrorCode.E31_ACTION_FAILURE
            assert action_error.__cause__ is business
            assert isinstance(close_error, LclError)
            assert close_error.code == RuntimeErrorCode.E36_RESOURCE_CLEANUP_FAILURE
            assert close_error.__cause__ is cleanup
            assert logged == [action_error, close_error]
        else:
            assert failure.exception.__cause__ is cleanup
            assert logged == [failure.exception]
    assert resource.calls == 1

# Shared implementation modules intentionally access owner state.
# pyright: reportPrivateUsage=false

"""Parent-first depth-first workflow execution.

Defines ``WorkflowRunState``, ``task_context_for``, ``record_exception``,
``raise_for_status``, ``finalize_manager``, ``add_skipped_task``,
``execute_task_action``, ``execute_action_and_children``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import get_type_hints

from lclang.error import (
    LclError,
    LclWorkflowError,
    WorkflowErrorCode,
    WorkflowException,
    WorkflowStatusStop,
)
from lclang.error.exception_base import LclStateError, LclValidationError
from lclang.error.failure_aggregation import contains_ordinary_failure
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.error.operation_guard import guard_async_failure, guard_constructor, guard_failure
from lclang.lang.runtime import Frame
from lclang.workflow.callback_timing import measure_callback
from lclang.workflow.execution_context import TaskContext, WorkflowExecutionContext
from lclang.workflow.execution_status import ExecutionStatus
from lclang.workflow.mappings import mapped_outputs, materialize_args
from lclang.workflow.mappings.record_mapping import record_type
from lclang.workflow.status_finalization import mark_unfinished
from lclang.workflow.status_manager import ExecutionStatusManager
from lclang.workflow.task_id import TaskID
from lclang.workflow.task_logging import log_mapping, log_task_error
from lclang.workflow.workflow_definition import TaskAction, TaskNode

# Statuses that stop declared workflow traversal.
# Unitless stop statuses below come from the workflow execution contract. The selected failure
# states prevent dependent child tasks from continuing after their prerequisites fail.
STOP_STATUSES = frozenset({ExecutionStatus.FAILURE, ExecutionStatus.ERROR})


@guard_constructor(LclValidationError, WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE)
@dataclass(slots=True)
class WorkflowRunState:
    """Retain mutable values private to one workflow execution.

    :param context: Public execution context.
    :param task_args: Materialized action arguments.
    :param task_outputs: Returned action outputs.
    :param callback_times: Callback nanoseconds by local task branch, owned by this run.
    :param recorded_failure: Last failure published by this run, independent of other runs.
    """

    context: WorkflowExecutionContext
    task_args: dict[TaskID, object]
    task_outputs: dict[TaskID, object]
    callback_times: dict[tuple[TaskID, ...], dict[str, int]] = field(
        default_factory=dict[tuple[TaskID, ...], dict[str, int]]
    )
    recorded_failure: LclError | None = None


@guard_failure(LclWorkflowError, WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE)
def task_context_for(
    state: WorkflowRunState,
    task: TaskNode,
    frame: Frame,
    stack: tuple[TaskID, ...],
) -> TaskContext:
    """Build one action-visible context.

    :param state: Current execution state.
    :param task: Current task definition.
    :param frame: Current task-local Frame.
    :param stack: Root-to-current task path.
    :returns: Detached task context.
    """
    source = state.context
    return TaskContext(
        source.is_dryrun,
        source.as_of_date,
        source.verbose_mode,
        source.logger,
        frame,
        task,
        list(stack),
        log_task_stack=(*source.log_task_prefix, *stack),
    )


@guard_failure(LclWorkflowError, WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE)
def record_exception(
    state: WorkflowRunState,
    manager: ExecutionStatusManager,
    branch: tuple[TaskID, ...],
    error: Exception,
    *,
    preserve_status: bool = False,
    code: str = WorkflowErrorCode.E31_ACTION_FAILURE,
) -> LclError:
    """Record one ordinary exception in status, logs, and the shared Frame.

    :param state: Current execution state.
    :param manager: Status manager owning the failure.
    :param branch: Root-to-originating-task identifier path.
    :param error: Original or synthetic exception.
    :param preserve_status: Whether an explicit status remains authoritative.
    :param code: Classified boundary used only for a native failure.
    :returns: Structured failure stored in the status and shared Frame.
    """
    error = wrap_failure(error, LclWorkflowError, code)
    if not preserve_status:
        manager.update(ExecutionStatus.ERROR, str(error))
    error.add_note(f"workflow task {'.'.join((*state.context.log_task_prefix, *branch))}")
    log_task_error(state.context, branch, manager.current.status, error, state.recorded_failure)
    state.context.frame.mixin({"__exception__": WorkflowException(error, branch[-1])})
    state.recorded_failure = error
    return error


@guard_failure(LclWorkflowError, WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE)
def raise_for_status(
    state: WorkflowRunState,
    manager: ExecutionStatusManager,
    branch: tuple[TaskID, ...],
) -> None:
    """Raise and record a synthetic exception for a stopping status.

    :param state: Current execution state.
    :param manager: Manager whose current status is inspected.
    :param branch: Root-to-owning-task identifier path.
    :raises WorkflowStatusStop: If the current status stops traversal.
    """
    status = manager.current.status
    if status not in STOP_STATUSES:
        return
    error = WorkflowStatusStop(
        f"task '{branch[-1]}' ended with {status.value}",
        code=WorkflowErrorCode.E31_TASK_STOPPED_BY_FAILURE_STATUS,
    )
    record_exception(state, manager, branch, error, preserve_status=True)
    raise error


@guard_failure(LclWorkflowError, WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE)
def finalize_manager(manager: ExecutionStatusManager) -> None:
    """Finalize one manager with automatic clean success.

    :param manager: Editable status manager.
    """
    if manager.current.status is ExecutionStatus.RUNNING and not manager.current.sub_tasks:
        manager.update(ExecutionStatus.SUCCESS)
    manager.finalize()


@guard_failure(LclWorkflowError, WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE)
def add_skipped_task(parent: ExecutionStatusManager, task: TaskNode) -> None:
    """Materialize one complete unexecuted task branch as skipped.

    :param parent: Parent status manager.
    :param task: Unexecuted task definition.
    """
    manager = parent.add_sub_task(task.task_id, task.title, ExecutionStatus.SKIPPED)
    for context in task.context_tasks:
        manager.add_sub_task(context.task_id, context.title, ExecutionStatus.SKIPPED).finalize()
    if task.task_action is not None:
        manager.add_sub_task(
            f"{task.task_id}$action", task.title, ExecutionStatus.SKIPPED
        ).finalize()
    for child in task.children:
        add_skipped_task(manager, child)
    manager.finalize()


@guard_async_failure(LclWorkflowError, WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE)
async def execute_task_action(
    state: WorkflowRunState,
    task: TaskNode,
    action: TaskAction,
    context: TaskContext,
    manager: ExecutionStatusManager,
    stack: tuple[TaskID, ...],
) -> None:
    """Execute and publish one action through its own status manager.

    :param state: Current workflow execution state.
    :param task: Current task definition.
    :param action: Callback declared by the task.
    :param context: Current action context.
    :param manager: Current action status manager.
    :param stack: Root-to-current task path.
    :raises LclStateError: If a validated action has lost its argument mapping.
    """
    if task.args_mapping is None:
        missing_mapping = LclStateError(
            "validated action is missing its argument mapping",
            code=WorkflowErrorCode.E31_VALIDATED_ACTION_IS_MISSING_ITS_ARGUMENT_MAPPING,
        )
        raise missing_mapping
    try:
        args = await materialize_args(task.args_mapping, context.frame)
    except Exception as error:
        failure = wrap_failure(error, LclWorkflowError, WorkflowErrorCode.E22_MAPPING_FAILURE)
        if failure is error:
            raise
        raise failure from failure.__cause__
    state.task_args[task.task_id] = args
    log_mapping(
        state.context,
        stack,
        task.args_mapping,
        args,
        output=False,
        frame=context.frame,
    )
    context._child_execution.action_active = True
    try:
        with measure_callback(state.callback_times.setdefault(stack, {}), "action"):
            output = await action(context, args, manager)
    except Exception as error:
        failure = wrap_failure(error, LclWorkflowError, WorkflowErrorCode.E31_ACTION_FAILURE)
        if failure is error:
            raise
        raise failure from failure.__cause__
    finally:
        context._child_execution.action_active = False
    return_type = get_type_hints(action).get("return")
    try:
        valid_output = type(output) is record_type(return_type)
    except TypeError, LclValidationError:
        valid_output = False
    if not valid_output:
        wrong_output = LclValidationError(
            "workflow action must return its annotated dataclass",
            code=WorkflowErrorCode.E31_WORKFLOW_ACTION_MUST_RETURN_ITS_ANNOTATED_DATACLASS,
        )
        raise wrong_output
    state.task_outputs[task.task_id] = output
    try:
        published = await mapped_outputs(task.outputs_mapping, output, state.context.frame)
        if published:
            state.context.frame.mixin(published)
    except Exception as error:
        failure = wrap_failure(error, LclWorkflowError, WorkflowErrorCode.E22_MAPPING_FAILURE)
        if failure is error:
            raise
        raise failure from failure.__cause__


@guard_async_failure(LclWorkflowError, WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE)
async def execute_action_and_children(
    state: WorkflowRunState,
    task: TaskNode,
    context: TaskContext,
    manager: ExecutionStatusManager,
    stack: tuple[TaskID, ...],
) -> bool:
    """Execute one action and its ordered declared children.

    :param state: Current workflow execution state.
    :param task: Current task definition.
    :param context: Current task context.
    :param manager: Current task status manager.
    :param stack: Root-to-current task path.
    :returns: Whether traversal may continue.
    """
    action = task.task_action
    if action is not None:
        action_manager = manager.add_sub_task(
            f"{task.task_id}$action", task.title, ExecutionStatus.RUNNING
        )
        try:
            await execute_task_action(state, task, action, context, action_manager, stack)
        except BaseException as error:
            if is_ordinary_failure(error):
                record_exception(state, action_manager, stack, error)
                raise
            if contains_ordinary_failure(error):
                action_manager.update(ExecutionStatus.ERROR, str(error))
            else:
                mark_unfinished(action_manager.current)
            raise
        finally:
            finalize_manager(action_manager)
        raise_for_status(state, action_manager, stack)
    if context._child_execution.children_skipped:
        return True
    for child in task.children:
        from lclang.workflow.workflow_runner import execute_task

        await execute_task(state, child, manager, (*stack, child.task_id), context.frame)
    return True

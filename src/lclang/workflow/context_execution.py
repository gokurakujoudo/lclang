"""Context acquisition and unwinding for workflow execution.

Defines ``execute_context_scope``.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from typing import cast

from lclang.error import LclWorkflowError, WorkflowErrorCode
from lclang.error.failure_aggregation import combine_failures, contains_ordinary_failure
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.error.operation_guard import guard_async_failure
from lclang.workflow.callback_timing import measure_callback
from lclang.workflow.execution_context import (
    TaskContext,
)
from lclang.workflow.execution_status import ExecutionStatus
from lclang.workflow.mappings import mapped_outputs, materialize_args
from lclang.workflow.status_finalization import mark_unfinished
from lclang.workflow.status_manager import ExecutionStatusManager
from lclang.workflow.task_execution import (
    WorkflowRunState,
    execute_action_and_children,
    finalize_manager,
    raise_for_status,
    record_exception,
)
from lclang.workflow.task_id import TaskID
from lclang.workflow.task_logging import (
    log_mapping,
    log_task_complete,
    log_task_start,
)
from lclang.workflow.workflow_definition import TaskNode


@guard_async_failure(LclWorkflowError, WorkflowErrorCode.E32_WORKFLOW_RUNNER_NATIVE_FAILURE)
async def execute_context_scope(
    state: WorkflowRunState,
    task: TaskNode,
    task_context: TaskContext,
    manager: ExecutionStatusManager,
    stack: tuple[TaskID, ...],
    index: int,
) -> bool:
    """Enter contexts recursively so ordinary async-exit suppression applies.

    :param state: Current execution state.
    :param task: Current task definition.
    :param task_context: Current action-visible context.
    :param manager: Current task status manager.
    :param stack: Root-to-current task path.
    :param index: Next context index.
    :returns: Whether traversal may continue.
    """
    if index == len(task.context_tasks):
        return await execute_action_and_children(state, task, task_context, manager, stack)
    definition = task.context_tasks[index]
    branch = (*stack, definition.task_id)
    context_manager = manager.add_sub_task(
        definition.task_id, definition.title, ExecutionStatus.RUNNING
    )
    log_task_start(state.context, branch, definition.title)
    times = state.callback_times.setdefault(branch, {})
    try:
        args = await materialize_args(definition.args_mapping, task_context.frame)
        log_mapping(
            state.context,
            branch,
            definition.args_mapping,
            args,
            output=False,
            frame=task_context.frame,
        )
        callback_context = replace(
            task_context, log_task_stack=(*state.context.log_task_prefix, *branch)
        )
        with measure_callback(times, "enter"):
            scope = cast(
                AbstractAsyncContextManager[object],
                definition.task_context(callback_context, args, context_manager),
            )
            resource = await scope.__aenter__()
    except BaseException as error:
        if is_ordinary_failure(error):
            error = record_exception(
                state,
                context_manager,
                branch,
                error,
                code=WorkflowErrorCode.E32_CONTEXT_ENTER_FAILURE,
            )
        elif contains_ordinary_failure(error):
            context_manager.update(ExecutionStatus.ERROR, str(error))
        else:
            mark_unfinished(context_manager.current)
        finalize_manager(context_manager)
        log_task_complete(state.context, branch, context_manager.current.status, times)
        raise error
    incoming: BaseException | None = None
    completed = False
    try:
        try:
            updates = await mapped_outputs(definition.outputs_mapping, resource, task_context.frame)
        except Exception as error:
            mapping_failure = record_exception(
                state, context_manager, branch, error, code=WorkflowErrorCode.E22_MAPPING_FAILURE
            )
            raise mapping_failure from mapping_failure.__cause__
        if updates:
            task_context.frame.mixin(updates)
        raise_for_status(state, context_manager, branch)
        completed = await execute_context_scope(
            state, task, task_context, manager, stack, index + 1
        )
    except BaseException as error:
        incoming = error
    try:
        with measure_callback(times, "exit"):
            exit_result = await scope.__aexit__(
                None if incoming is None else type(incoming),
                incoming,
                None if incoming is None else incoming.__traceback__,
            )
            suppressed = (
                incoming is not None and is_ordinary_failure(incoming) and bool(exit_result)
            )
    except BaseException as error:
        cleanup = (
            wrap_failure(error, LclWorkflowError, WorkflowErrorCode.E32_CONTEXT_EXIT_FAILURE)
            if is_ordinary_failure(error)
            else error
        )
        failure = combine_failures(incoming, cleanup, code=WorkflowErrorCode.E35_COMPOSITE_FAILURE)
        if is_ordinary_failure(error):
            recorded = (
                failure
                if is_ordinary_failure(failure)
                else wrap_failure(
                    error, LclWorkflowError, WorkflowErrorCode.E32_CONTEXT_EXIT_FAILURE
                )
            )
            record_exception(state, context_manager, branch, recorded)
            manager.update(ExecutionStatus.ERROR)
        elif contains_ordinary_failure(error):
            context_manager.update(ExecutionStatus.ERROR, str(error))
            manager.update(ExecutionStatus.ERROR)
        else:
            mark_unfinished(context_manager.current)
        finalize_manager(context_manager)
        log_task_complete(state.context, branch, context_manager.current.status, times)
        log_mapping(
            state.context,
            branch,
            definition.outputs_mapping,
            resource,
            output=True,
            frame=task_context.frame,
        )
        raise failure from failure.__cause__
    finalize_manager(context_manager)
    log_task_complete(state.context, branch, context_manager.current.status, times)
    log_mapping(
        state.context,
        branch,
        definition.outputs_mapping,
        resource,
        output=True,
        frame=task_context.frame,
    )
    if incoming is not None:
        if suppressed and context_manager.current.status is ExecutionStatus.FAILURE_COVERED:
            manager.update(ExecutionStatus.FAILURE_COVERED)
            return False
        raise incoming
    raise_for_status(state, context_manager, branch)
    return completed

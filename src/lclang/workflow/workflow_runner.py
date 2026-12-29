# Shared implementation modules intentionally access owner state.
# pyright: reportPrivateUsage=false

"""Context unwinding and task lifecycle for workflow execution.

Defines ``add_skipped_task``, ``add_unexecuted_statuses``, ``execute_task``, ``execute_workflow``.
"""

from __future__ import annotations

from lclang.error import LclWorkflowError, WorkflowErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.failure_aggregation import combine_failures, contains_ordinary_failure
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.error.operation_guard import guard_async_failure, guard_failure
from lclang.lang.common.identifiers import ModuleName
from lclang.lang.runtime import Frame, Module
from lclang.workflow.context_execution import execute_context_scope
from lclang.workflow.execution_context import (
    WorkflowExecutionContext,
    WorkflowExecutionResult,
)
from lclang.workflow.execution_status import ExecutionStatus
from lclang.workflow.status_finalization import mark_unfinished
from lclang.workflow.status_manager import ExecutionStatusManager
from lclang.workflow.task_execution import (
    WorkflowRunState,
    execute_action_stage,
    finalize_manager,
    record_exception,
    task_context_for,
)
from lclang.workflow.task_id import TaskID
from lclang.workflow.task_logging import (
    branch_text,
    log_mapping,
    log_task_complete,
    log_task_start,
)
from lclang.workflow.variable_default import execution_defaults
from lclang.workflow.workflow_definition import TaskNode, Workflow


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


@guard_failure(LclWorkflowError, WorkflowErrorCode.E32_WORKFLOW_RUNNER_NATIVE_FAILURE)
def add_unexecuted_statuses(
    manager: ExecutionStatusManager,
    task: TaskNode,
    *,
    omit_children: bool = False,
) -> None:
    """Append every context and child not already represented in status.

    :param manager: Current task status manager.
    :param task: Current task definition.
    :param omit_children: Whether the action deliberately omitted child status records.
    """
    existing = {child.task_name for child in manager.current.sub_tasks}
    for definition in task.context_tasks:
        if definition.task_id not in existing:
            manager.add_sub_task(
                definition.task_id, definition.title, ExecutionStatus.SKIPPED
            ).finalize()
    if task.task_action is not None and f"{task.task_id}$action" not in existing:
        manager.add_sub_task(
            f"{task.task_id}$action", task.title, ExecutionStatus.SKIPPED
        ).finalize()
    if omit_children:
        return
    existing = {child.task_name for child in manager.current.sub_tasks}
    for child in task.children:
        if child.task_id not in existing:
            add_skipped_task(manager, child)


@guard_async_failure(LclWorkflowError, WorkflowErrorCode.E32_WORKFLOW_RUNNER_NATIVE_FAILURE)
async def execute_task(
    state: WorkflowRunState,
    task: TaskNode,
    parent: ExecutionStatusManager,
    stack: tuple[TaskID, ...],
    parent_frame: Frame | None = None,
) -> None:
    """Execute and finalize one declared task node.

    :param state: Current workflow execution state.
    :param task: Task definition to execute.
    :param parent: Parent status manager.
    :param stack: Root-to-current task path.
    :param parent_frame: Parent task lookup environment, or the shared Frame for the root.
    """
    manager = parent.add_sub_task(task.task_id, task.title, ExecutionStatus.RUNNING)
    log_task_start(state.context, stack, task.title)
    frame = (state.context.frame if parent_frame is None else parent_frame).derive(
        Module(ModuleName(str(task.task_id)), {}),
        {"__task_id_branch__": branch_text(stack)},
    )
    context = task_context_for(state, task, frame, stack)

    async def execute_action_and_children() -> None:
        """Run the parent action before descending into each eligible subtree."""
        await execute_action_stage(state, task, context, manager, stack)
        if context._child_execution.children_skipped:
            return
        for child in task.children:
            await execute_task(state, child, manager, (*stack, child.task_id), frame)

    pending: BaseException | None = None
    completed = False
    try:
        completed = await execute_context_scope(
            state, task, context, manager, stack, execute_action_and_children
        )
    except BaseException as error:
        pending = error
    if pending is not None or not completed:
        add_unexecuted_statuses(
            manager,
            task,
            omit_children=context._child_execution.children_skipped,
        )
    try:
        await frame.close()
    except BaseException as error:
        cleanup = (
            wrap_failure(error, LclWorkflowError, WorkflowErrorCode.E32_FRAME_CLOSE_FAILURE)
            if is_ordinary_failure(error)
            else error
        )
        pending = combine_failures(pending, cleanup, code=WorkflowErrorCode.E35_COMPOSITE_FAILURE)
        if is_ordinary_failure(error):
            recorded = (
                pending
                if is_ordinary_failure(pending)
                else wrap_failure(
                    error, LclWorkflowError, WorkflowErrorCode.E32_FRAME_CLOSE_FAILURE
                )
            )
            record_exception(state, manager, stack, recorded)
    if pending is not None and not is_ordinary_failure(pending):
        if contains_ordinary_failure(pending):
            manager.update(ExecutionStatus.ERROR, str(pending))
        else:
            mark_unfinished(manager.current)
    finalize_manager(manager)
    log_task_complete(state.context, stack, manager.current.status, state.callback_times.get(stack))
    output = state.task_outputs.get(task.task_id)
    if output is not None:
        log_mapping(
            state.context,
            stack,
            task.outputs_mapping,
            output,
            output=True,
            frame=frame,
        )
    if pending is not None:
        raise pending


@guard_async_failure(LclWorkflowError, WorkflowErrorCode.E32_WORKFLOW_RUNNER_NATIVE_FAILURE)
async def execute_workflow(
    workflow: Workflow,
    context: WorkflowExecutionContext,
) -> WorkflowExecutionResult:
    """Execute one validated workflow and capture ordinary failures.

    :param workflow: Reusable workflow definition.
    :param context: Execution metadata and borrowed Frame.
    :returns: Final status tree and materialized action values.
    :raises LclValidationError: If *context* has the wrong public type.
    """
    if not isinstance(context, WorkflowExecutionContext):
        raise LclValidationError(
            "workflow execution context has the wrong type",
            code=WorkflowErrorCode.E32_WORKFLOW_EXECUTION_CONTEXT_HAS_THE_WRONG_TYPE,
        )
    if workflow.lcl_mixin:
        context.frame.mixin(dict(workflow.lcl_mixin))
    manager = ExecutionStatusManager(workflow.title, status=ExecutionStatus.RUNNING)
    state = WorkflowRunState(context, {}, {})
    branch = (workflow.root_task.task_id,)
    pending: BaseException | None = None
    try:
        async with execution_defaults(workflow, context.frame):
            try:
                await execute_task(state, workflow.root_task, manager, branch)
            except BaseException as error:
                # Keep the task outcome separate until the defaults Frame has closed.
                pending = error
                if is_ordinary_failure(error) and error is not state.recorded_failure:
                    pending = record_exception(
                        state,
                        manager,
                        branch,
                        error,
                        code=WorkflowErrorCode.E32_WORKFLOW_RUNNER_NATIVE_FAILURE,
                    )
    except BaseException as error:
        scope_failure = (
            wrap_failure(
                error, LclWorkflowError, WorkflowErrorCode.E32_WORKFLOW_RUNNER_NATIVE_FAILURE
            )
            if is_ordinary_failure(error)
            else error
        )
        pending = combine_failures(
            pending, scope_failure, code=WorkflowErrorCode.E35_COMPOSITE_FAILURE
        )
        if is_ordinary_failure(scope_failure):
            record_exception(
                state,
                manager,
                branch,
                pending if is_ordinary_failure(pending) else scope_failure,
            )
    if pending is not None and not is_ordinary_failure(pending):
        raise pending
    finalize_manager(manager)
    return WorkflowExecutionResult(
        manager.current, context.frame, dict(state.task_args), dict(state.task_outputs)
    )

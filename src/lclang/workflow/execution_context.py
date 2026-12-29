"""Public workflow execution context and failure values.

Defines ``WorkflowExecutionContext``, ``TaskChildExecution``, ``TaskContext``,
``WorkflowExecutionResult``, ``FailureCoveringContextTask``.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Iterable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING

from lclang.error import LclWorkflowError, WorkflowErrorCode
from lclang.error.exception_base import LclStateError, LclValidationError
from lclang.error.failure_aggregation import combine_failures
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.error.operation_guard import guard_async_failure, guard_constructor, guard_failure
from lclang.lang.runtime import Frame
from lclang.logger import Logger
from lclang.workflow.execution_status import ExecutionStatus, ExecutionStatusTree
from lclang.workflow.log_identity import validate_log_stack
from lclang.workflow.status_manager import ExecutionStatusManager
from lclang.workflow.task_id import TaskID

if TYPE_CHECKING:
    import lclang.workflow
else:
    import lclang


@guard_constructor(LclValidationError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class WorkflowExecutionContext:
    """Supply metadata and the shared Frame for one workflow execution.

    :param is_dryrun: Whether actions should avoid supported side effects.
    :param as_of_date: Effective business date.
    :param verbose_mode: Whether verbose diagnostics are active.
    :param logger: Standard-library execution logger.
    :param frame: Borrowed shared execution Frame.
    :param log_task_prefix: Keyword-only log path preceding this workflow's local task IDs.
    """

    is_dryrun: bool
    as_of_date: date
    verbose_mode: bool
    logger: logging.Logger | Logger
    frame: Frame
    log_task_prefix: tuple[str, ...] = field(default=(), kw_only=True)

    def __post_init__(self) -> None:
        """Validate the optional log prefix without changing local task identity.

        :raises LclValidationError: If the prefix is not a tuple of nonempty strings.
        """
        validate_log_stack(self.log_task_prefix)


@guard_constructor(LclValidationError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
@dataclass(slots=True)
class TaskChildExecution:
    """Retain child traversal decisions for one task execution.

    :param action_active: Whether the action is currently running.
    :param children_skipped: Irreversible request to omit the entire child subtree.
    """

    action_active: bool = False
    children_skipped: bool = False


@guard_constructor(LclValidationError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class TaskContext:
    """Expose services and identity for one executing task node.

    :param is_dryrun: Workflow dry-run signal.
    :param as_of_date: Effective business date.
    :param verbose_mode: Whether verbose diagnostics are active.
    :param logger: Execution logger.
    :param frame: Current task-local Frame.
    :param task_node: Current immutable task definition.
    :param task_id_stack: Root-to-current task identifier path.
    :param log_task_stack: Keyword-only complete log path, or empty to use local task IDs.
    """

    is_dryrun: bool
    as_of_date: date
    verbose_mode: bool
    logger: logging.Logger | Logger
    frame: Frame
    task_node: lclang.workflow.TaskNode
    task_id_stack: list[TaskID]
    log_task_stack: tuple[str, ...] = field(default=(), kw_only=True)
    _child_execution: TaskChildExecution = field(
        default_factory=TaskChildExecution,
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        """Validate the optional callback log path while keeping business IDs local.

        :raises LclValidationError: If the log stack is not a tuple of nonempty strings.
        """
        validate_log_stack(self.log_task_stack)

    @guard_failure(LclWorkflowError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
    def log_event(
        self,
        event: str,
        *,
        level: int = logging.INFO,
        record: object | None = None,
        fields: Iterable[str] = (),
        masked_fields: Iterable[str] = (),
        **values: object,
    ) -> None:
        """Log a business event with explicit fields and pre-read masking.

        :param event: Application event name.
        :param level: Standard-library severity, defaulting to INFO.
        :param record: Optional dataclass instance; only selected fields are read.
        :param fields: Direct record fields in display order.
        :param masked_fields: Record or keyword names redacted before reading or formatting.
        :param values: Additional named values with no inferred identity-based masking.
        :raises LclValidationError: If an enabled event supplies a non-dataclass record.
        :raises LclValidationError: If selected fields are unknown, repeated, or conflict with
           values.
        :raises Exception: If an unmasked selected getter or logger raises.
        """
        from lclang.workflow.application_event import emit_event

        emit_event(self, event, level, record, fields, masked_fields, values)

    @guard_failure(LclWorkflowError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
    def skip_children(self) -> None:
        """Omit this task's child subtrees without creating status records.

        The request is idempotent and survives subsequent action or cleanup
        failures. It does not stop the action or prevent output publication.

        :raises LclStateError: If called outside the action's active lifetime.
        """
        if not self._child_execution.action_active:
            raise LclStateError(
                "skip_children is only available during the task action",
                code=WorkflowErrorCode.E33_SKIP_CHILDREN_IS_ONLY_AVAILABLE_DURING_THE_TASK_ACTION,
            )
        self._child_execution.children_skipped = True


@guard_constructor(LclValidationError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class WorkflowExecutionResult:
    """Return workflow status, shared values, and materialized action values.

    :param execution_status: Finalized status tree.
    :param execution_frame: Borrowed shared Frame after publication; for
       ``execute_in_task``, usable only inside its asynchronous call scope.
    :param task_args: Successfully materialized action arguments by task ID.
    :param task_outputs: Successfully returned action outputs by task ID.
    """

    execution_status: ExecutionStatusTree
    execution_frame: Frame
    task_args: dict[TaskID, object]
    task_outputs: dict[TaskID, object]


class FailureCoveringContextTask[ArgsT, ResourceT]:
    """Template an async context that covers an inner ordinary exception."""

    @guard_async_failure(LclWorkflowError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
    async def acquire(
        self,
        context: TaskContext,
        args: ArgsT,
        status_mgr: ExecutionStatusManager,
    ) -> ResourceT:
        """Acquire and return the context resource.

        :param context: Current task context.
        :param args: Materialized context arguments.
        :param status_mgr: Context-task status manager.
        :returns: Acquired resource output.
        :raises LclStateError: Unless a subclass implements acquisition.
        """
        raise LclStateError(
            "context resource acquisition is not implemented",
            code=WorkflowErrorCode.E33_CONTEXT_ACQUIRE_UNIMPLEMENTED,
        )

    @guard_async_failure(LclWorkflowError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
    async def handle_exception(
        self,
        context: TaskContext,
        args: ArgsT,
        status_mgr: ExecutionStatusManager,
        resource: ResourceT,
        exception: Exception,
    ) -> None:
        """Confirm one inner exception has been handled.

        :param context: Current task context.
        :param args: Materialized context arguments.
        :param status_mgr: Context-task status manager.
        :param resource: Acquired context resource.
        :param exception: Inner ordinary exception.
        :raises LclStateError: Unless a subclass implements handling.
        """
        raise LclStateError(
            "context exception handling is not implemented",
            code=WorkflowErrorCode.E33_CONTEXT_HANDLER_UNIMPLEMENTED,
        )

    @guard_async_failure(LclWorkflowError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
    async def release(
        self,
        context: TaskContext,
        args: ArgsT,
        status_mgr: ExecutionStatusManager,
        resource: ResourceT,
    ) -> None:
        """Release a resource after clean or exceptional execution.

        :param context: Current task context.
        :param args: Materialized context arguments.
        :param status_mgr: Context-task status manager.
        :param resource: Acquired context resource.
        """

    @asynccontextmanager
    async def scope(
        self,
        context: TaskContext,
        args: ArgsT,
        status_mgr: ExecutionStatusManager,
    ) -> AsyncGenerator[ResourceT]:
        """Run acquisition, optional covering, and release.

        :param context: Current task context.
        :param args: Materialized context arguments.
        :param status_mgr: Context-task status manager.
        :returns: Async iterator yielding the acquired resource.
        :raises LclErrorGroup: If business, handling or release failures occur together.
        :raises BaseException: If acquisition or release fails, or a control signal propagates.
        """
        try:
            resource = await self.acquire(context, args, status_mgr)
        except Exception as error:
            failure = wrap_failure(
                error, LclWorkflowError, WorkflowErrorCode.E32_CONTEXT_ENTER_FAILURE
            )
            raise failure from failure.__cause__
        covered = False
        pending: BaseException | None = None
        try:
            yield resource
        except BaseException as exception:
            if not is_ordinary_failure(exception):
                pending = exception
            else:
                try:
                    await self.handle_exception(context, args, status_mgr, resource, exception)
                    covered = True
                except BaseException as error:
                    handling = (
                        wrap_failure(
                            error, LclWorkflowError, WorkflowErrorCode.E33_CONTEXT_HANDLING_FAILURE
                        )
                        if is_ordinary_failure(error)
                        else error
                    )
                    pending = combine_failures(
                        exception, handling, code=WorkflowErrorCode.E35_COMPOSITE_FAILURE
                    )
        try:
            await self.release(context, args, status_mgr, resource)
        except BaseException as error:
            cleanup = (
                wrap_failure(error, LclWorkflowError, WorkflowErrorCode.E32_CONTEXT_EXIT_FAILURE)
                if is_ordinary_failure(error)
                else error
            )
            pending = combine_failures(
                pending, cleanup, code=WorkflowErrorCode.E35_COMPOSITE_FAILURE
            )
        if pending is not None:
            raise pending
        if covered:
            status_mgr.update(ExecutionStatus.FAILURE_COVERED)

    @guard_failure(LclWorkflowError, WorkflowErrorCode.E33_WORKFLOW_CONTEXT_NATIVE_FAILURE)
    def __call__(
        self,
        context: TaskContext,
        args: ArgsT,
        status_mgr: ExecutionStatusManager,
    ) -> AbstractAsyncContextManager[ResourceT]:
        """Return one fresh covering scope.

        :param context: Current task context.
        :param args: Materialized context arguments.
        :param status_mgr: Context-task status manager.
        :returns: Async context manager for this invocation.
        """
        return self.scope(context, args, status_mgr)

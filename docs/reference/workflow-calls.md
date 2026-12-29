# Calling workflows from task actions

Use `Workflow.execute_in_task(context, status_mgr, name=..., preset=...)` when
an action discovers its work items at runtime. It returns an **asynchronous
context manager**. Entering the scope executes the child workflow to completion
and yields its native `WorkflowExecutionResult`; leaving closes the owned Frame.
Use ordinary declared children when the task structure is known in advance.

## Input, result and lifetime

Each call creates a fresh Frame with the standard runtime and explicit `preset`
bindings. It inherits the parent's dry-run flag, effective date, verbosity and
logger. Child log paths retain the parent's full task path and the explicit call
name before the child's local path; local task identifiers remain unchanged.
Call lifecycle records use `Workflow call started/completed/error: [path]` and
the default short lifecycle layout. It does not inherit parent configuration, variables, cached values or
outputs. Bindings are shallow: explicitly passed mutable objects remain shared.
The workflow's own `lcl_mixin` has the same precedence as direct `execute` and
overrides an identically named preset binding.

The returned `task_args` and `task_outputs` contain only values actually
materialized by execution. They remain available after scope exit. The
`execution_frame` is usable **inside** the `async with` body and closed afterward.
Resources referenced by retained values may consequently be closed too.
Task Context resources already leave their normal scopes before the child
execution returns; this API does not extend those scopes.

This ownership differs from direct `Workflow.execute`, which borrows a
caller-owned Frame and never closes that Frame. Child output bindings stay in
the child Frame. Return a summary from the parent action and use its normal
`outputs_mapping` to publish selected results to the parent workflow.

<!-- lclang-doc-exec -->
```python
import asyncio
import logging
from dataclasses import dataclass
from datetime import date

from lclang.lang import define_frame
from lclang.workflow import (
    ExecutionStatus,
    ExecutionStatusManager,
    TaskContext,
    TaskID,
    WorkflowExecutionContext,
    define_task,
    define_variable,
    define_workflow,
)


@dataclass
class Item:
    value: int


@dataclass
class Batch:
    values: list[int]


@dataclass
class Summary:
    total: int


async def increment(
    context: TaskContext, args: Item, status_mgr: ExecutionStatusManager,
) -> Item:
    return Item(args.value + 1)


child = define_workflow("Increment one item", define_task(
    "increment", "Increment", task_action=increment,
    args_mapping=Item(define_variable[int]("source").quote),
    outputs_mapping=Item(define_variable[int]("target").quote),
))


async def process_batch(
    context: TaskContext, args: Batch, status_mgr: ExecutionStatusManager,
) -> Summary:
    total = 0
    for index, value in enumerate(args.values):
        async with child.execute_in_task(
            context, status_mgr, name=f"item-{index}", preset={"source": value},
        ) as result:
            assert result.execution_status.status is ExecutionStatus.SUCCESS
            total += await result.execution_frame.get("target")
        assert result.execution_frame.closed
        assert result.task_outputs[TaskID("increment")] == Item(value + 1)
    return Summary(total)


async def main() -> None:
    workflow = define_workflow("Batch", define_task(
        "batch", "Process batch", task_action=process_batch,
        args_mapping=Batch([1, 2, 3]),
        outputs_mapping=Summary(define_variable[int]("total").quote),
    ))
    async with define_frame() as frame:
        result = await workflow.execute(WorkflowExecutionContext(
            False, date(2026, 9, 23), False, logging.getLogger("batch-calls"), frame,
        ))
        assert result.execution_status.status is ExecutionStatus.SUCCESS
        assert await frame.get("total") == 9
        assert not frame.has("target")
        action_status = result.execution_status.sub_tasks[0].sub_tasks[0]
        assert action_status.task_name == "batch$action"
        assert len(action_status.sub_tasks) == 3


asyncio.run(main())
```

Each unique `item-N` node belongs to the parent action's `batch$action` status
node. The same child definition executes against separate inputs and Frames on every iteration.
Only `total` crosses back through the parent's explicit output mapping.

## Status and failure behavior

The call name must be nonempty and distinct from existing child status nodes,
declared children and Context Task IDs. The context must belong to an active
action and the supplied parent manager must accept new children. These checks
and preset validation happen before creating the Frame or running the workflow.
The helper supports sequential, awaited calls; it adds no scheduler, retries
or implicit parallelism.

The action receives a detached copy of completed child status nodes. Parent
updates and finalization cannot change the returned native tree. A root task
with neither an action nor Context Tasks is omitted from the parent display;
roots with behavior or resource scopes stay visible. The result's own tree is
never flattened.

| Outcome | Result and parent behavior |
| --- | --- |
| Child `SUCCESS`, `FAILURE`, or `FAILURE_COVERED` | Yield the native result unchanged and attach its status to the parent tree. |
| Child `ERROR` or unexpected ordinary execution exception | Yield an `ERROR` result and attach its status to the parent tree. |
| Frame setup exception | Mark the call `ERROR` and propagate the exception; never substitute or close the parent Frame. |
| Exception in the `async with` body | Close the child Frame, mark the call `ERROR`, and propagate the exception. |
| Final Frame cleanup failure without cancellation | Retain child values and task nodes, mark the native result and call `ERROR`, and propagate the cleanup failure. |
| Cancellation | Finish owned cleanup and propagate cancellation unchanged. An interrupted call is `FAILURE`; if cleanup fails, the call is `ERROR` and the cleanup failure remains in the cancellation's cause. A completed native child result retains its status. |
| Another nonordinary exception | Finish owned cleanup and propagate; do not convert it into a business result. |

Cancelling a waiter a second time leaves Frame cleanup running. The first
cancellation propagates after cleanup finishes. Its cause retains later
interruptions and any cleanup failure. A cleanup failure marks the call node
`ERROR` even when cancellation leaves the completed child result unchanged.

A child failure does not interrupt the parent action's loop. Inspect each
returned `result.execution_status` for the child outcome. The action status is
aggregated after output validation and publication, unless the action explicitly
set a non-`RUNNING` status. The task then aggregates its action, context tasks,
and declared child tasks when the task finishes.
An unhandled `FAILURE` or `ERROR` stops dependent declared tasks;
`FAILURE_COVERED` remains visible and permits later siblings to run. Setup,
body, and cleanup exceptions that escape the action also mark it `ERROR`.
Multiple ordinary body/cleanup failures are retained in an exception group.
Start and completion logs include the call name, workflow title and status,
without automatically logging the preset payload.

See [errors and diagnostic codes](errors.md) for exception fields, specific
codes, cause chains, and executable troubleshooting examples. Ordinary library
validation uses `LclValidationError`; native callback and operation failures
retain their original exception in `__cause__`.

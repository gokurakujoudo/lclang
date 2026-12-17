"""Run a routed workflow with a selectable first action and a later sibling."""

import asyncio
from dataclasses import dataclass

from lclang.cli import CliEntrance, Command, CommandGroup
from lclang.workflow import (
    ExecutionStatus,
    ExecutionStatusManager,
    TaskContext,
    define_task,
    define_variable,
    define_workflow,
)


@dataclass
class Outcome:
    """Requested action outcome for this invocation."""

    status: str


async def settle(
    context: TaskContext, args: Outcome, status_mgr: ExecutionStatusManager
) -> Outcome:
    """Record a status before the last task gets a chance to run."""
    if args.status == "cancel":
        raise asyncio.CancelledError
    status_mgr.update(ExecutionStatus(args.status))
    return args


def make_command() -> Command:
    """Expose a variable through the same command in process and subprocess tests."""
    status = define_variable[str]("outcome", default="SUCCESS")
    first = define_task("first", "First", task_action=settle, args_mapping=Outcome(status.quote))
    last = define_task("last", "Last")
    root = define_task("root", "Root", children=[first, last])
    workflow = define_workflow("Daily settlement", root, lcl_mixin={"lunch.options": ["rice"]})
    return workflow.to_cli("settle", "Run settlement")


if __name__ == "__main__":
    admin = CommandGroup("admin", "Admin", [make_command()])
    application = CliEntrance(CommandGroup("root", "Root", [admin]))
    raise SystemExit(asyncio.run(application.run()))

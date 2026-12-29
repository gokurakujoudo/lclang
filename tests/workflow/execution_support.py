"""Typed values and per-run metadata for workflow execution scenarios."""

import logging
from dataclasses import dataclass
from datetime import date

import lclang.workflow as wf
from lclang.lang import Frame
from tests.workflow.call_support import Value


@dataclass
class NumberArgs:
    """One numeric task input."""

    value: int


@dataclass
class NumberOutputs:
    """One numeric task output."""

    value: int


def execution_context(frame: Frame) -> wf.WorkflowExecutionContext:
    """Return one deterministic workflow execution context."""
    return wf.WorkflowExecutionContext(
        is_dryrun=False,
        as_of_date=date(2026, 8, 27),
        verbose_mode=False,
        logger=logging.getLogger("workflow-test"),
        frame=frame,
    )


def make_action_context(frame: Frame) -> wf.WorkflowExecutionContext:
    """Supply fixed metadata to a workflow execution."""
    return wf.WorkflowExecutionContext(
        False, date(2026, 1, 1), False, logging.getLogger("action-status"), frame
    )


async def echo(
    context: wf.TaskContext, args: Value, status_mgr: wf.ExecutionStatusManager
) -> Value:
    """Return one value without explicitly updating action status."""
    return args

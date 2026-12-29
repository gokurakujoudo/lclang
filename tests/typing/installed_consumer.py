"""Check public annotations and concrete types from an installed consumer's perspective."""

import asyncio
import inspect
from typing import assert_type, get_type_hints

import lclang
import lclang.cli
import lclang.config
import lclang.error
import lclang.lang
import lclang.lang.analysis
import lclang.lang.ast
import lclang.lang.common
import lclang.lang.engine
import lclang.lang.runtime
import lclang.lang.runtime.frame
import lclang.lang.stdlib
import lclang.lang.types
import lclang.logger
import lclang.utils
import lclang.workflow
from lclang.lang import Frame, Module, define_frame, define_module

PUBLIC_MODULES = (
    lclang,
    lclang.lang,
    lclang.lang.analysis,
    lclang.error,
    lclang.lang.ast,
    lclang.lang.common,
    lclang.lang.engine,
    lclang.lang.runtime,
    lclang.lang.runtime.frame,
    lclang.config,
    lclang.cli,
    lclang.workflow,
    lclang.utils,
    lclang.lang.stdlib,
    lclang.lang.types,
    lclang.logger,
)


def check_type_hints() -> None:
    """Resolve public classes, functions and selected operations without injected names."""
    for module in PUBLIC_MODULES:
        for name in module.__all__:
            value = getattr(module, name)
            if inspect.isclass(value) or inspect.isfunction(value):
                get_type_hints(value)
    for target in (
        lclang.error.AnalysisDiagnostic.__init__,
        lclang.error.DiagnosticValue.__init__,
        lclang.error.WorkflowException.__init__,
        lclang.lang.runtime.VariableInspectionTree.__init__,
        lclang.lang.runtime.Frame.get,
        lclang.workflow.TaskContext.__init__,
        lclang.workflow.TaskVar[int].field,
        lclang.workflow.Workflow.execute,
        lclang.workflow.Workflow.execute_in_task,
        lclang.workflow.Workflow.to_cli,
        lclang.cli.CliParams.__init__,
        lclang.logger.LoggerHandlerConfig.__init__,
    ):
        assert get_type_hints(target)


async def evaluate_total() -> None:
    """Check the Module, Frame and result annotations in a real evaluation."""
    module = assert_type(define_module("invoice", {"total": "amount * 2"}), Module)
    async with define_frame(module, preset={"amount": 22}) as frame:
        assert_type(frame, Frame)
        assert assert_type(await frame.get("total"), object) == 44


if __name__ == "__main__":
    check_type_hints()
    asyncio.run(evaluate_total())

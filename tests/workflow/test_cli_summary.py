"""Workflow summaries at the CLI resource, logging and process boundaries."""

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import pytest

from lclang.cli import CliEntrance, CliResultStatus, CommandGroup
from lclang.cli.frame_stack import FrameStack
from lclang.cli.workflow_cli_result import WorkflowCliResult
from lclang.logger import Logger
from lclang.logger.logging_takeover import LoggingTakeover
from lclang.workflow import (
    ExecutionStatus,
    ExecutionStatusManager,
    TaskContext,
    define_task,
    define_workflow,
)
from tests.workflow.call_support import Value, make_child
from tests.workflow.summary_command import make_command


@pytest.mark.parametrize("dryrun", [False, True])
@pytest.mark.parametrize(
    "status, code", [("SUCCESS", 0), ("FAILURE", 1), ("ERROR", 2), ("FAILURE_COVERED", 3)]
)
def test_summary_matches_process_exit(status: str, code: int, dryrun: bool) -> None:
    """The root and the last task can disagree in either execution mode."""
    script = Path(__file__).with_name("summary_command.py")
    with TemporaryDirectory() as directory:
        completed = subprocess.run(
            [
                sys.executable,
                str(script),
                "admin",
                "settle",
                "-o",
                "outcome",
                status,
                "-o",
                "logger.file.app.directory",
                directory,
                *(["--dryrun"] if dryrun else []),
            ],
            env={
                **os.environ,
                "PYTHONPATH": str(script.parents[2] / "src"),
                "PYTHONIOENCODING": "utf-8",
            },
            cwd=directory,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        assert completed.returncode == code, completed.stderr
        assert completed.stdout == ""
        (path,) = Path(directory).glob("*.log")
        content = path.read_text(encoding="utf-8")
    for output in (completed.stderr, content):
        assert f"Workflow completed: [admin.settle] {status}:" in output
        assert ("Workflow task started: [root] Root (dryrun)" in output) is dryrun
        last = "SUCCESS" if code in (0, 3) else "SKIPPED"
        assert f"└─ [{last}] last: Last" in output
        assert "lunch option:" in output
        summary = f"workflow=admin.settle root_status={status} exit_code={completed.returncode}"
        assert output.count("root_status=") == 1
        assert output.splitlines()[-1].endswith(summary)
        assert "| INFO " in output.splitlines()[-1]
        roots = re.findall(r"^\[([A-Z_]+)\] WORKFLOW: (.+)$", output, re.MULTILINE)
        assert len(roots) == 1 and roots[0][0] == status
        assert roots[0][1].startswith("Daily settlement")


@pytest.mark.parametrize("status", ["SUCCESS", "FAILURE_COVERED"])
def test_cleanup_retains_root_status(
    status: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Closing command resources can change the code after the workflow returns."""
    close = FrameStack.close

    async def fail_close(stack: FrameStack) -> None:
        if not stack.closed:
            await close(stack)
            raise OSError("command resource failed")

    monkeypatch.setattr(FrameStack, "close", fail_close)
    with TemporaryDirectory() as directory:
        argv = [
            "python",
            "run.py",
            "-o",
            "outcome",
            status,
            "-o",
            "logger.file.app.directory",
            directory,
        ]
        assert asyncio.run(make_command().run(argv)) == 2
        content = next(Path(directory).glob("*.log")).read_text(encoding="utf-8")
    for output in (capsys.readouterr().err, content):
        assert output.count("Error in cleaning up command") == 1
        assert "command resource failed" in output
        assert output.count("root_status=") == 1
        assert output.splitlines()[-1].endswith(f"workflow=settle root_status={status} exit_code=2")


def test_invocations_keep_separate_results(capsys: pytest.CaptureFixture[str]) -> None:
    """Cancellation, rejected arguments and filtering leave no stale completion."""
    command = make_command()
    argv = ["python", "run.py"]
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(command.run([*argv, "-o", "outcome", "cancel"]))
    assert "root_status=" not in capsys.readouterr().err
    assert asyncio.run(command.run([*argv, "-o", "unknown", "1"])) == 2
    assert "root_status=" not in capsys.readouterr().err
    filtered_argv = [*argv, "-o", "outcome", "FAILURE", "-o", "logger.console.level", "WARNING"]
    assert asyncio.run(command.run(filtered_argv)) == 1
    filtered = capsys.readouterr().err
    assert "Workflow completed: [settle] FAILURE:" in filtered
    assert "root_status=" not in filtered
    for status, code in (("FAILURE_COVERED", 3), ("SUCCESS", 0)):
        assert asyncio.run(command.run([*argv, "--verbose", "-o", "outcome", status])) == code
        output = capsys.readouterr().err
        assert output.count("root_status=") == 1
        assert output.splitlines()[-1].endswith(
            f"workflow=settle root_status={status} exit_code={code}"
        )
    entrance = CliEntrance(CommandGroup("root", "Root", [command]))
    for args in (["settle", "--help"], ["--version"]):
        assert asyncio.run(entrance.run([*argv, *args])) == 0
        streams = capsys.readouterr()
        assert streams.out and "root_status=" not in streams.out + streams.err


def test_nested_call_produces_one_root_and_summary(capsys: pytest.CaptureFixture[str]) -> None:
    """Even a call name with the marker is indented beneath the execution root."""
    child = make_child(ExecutionStatus.FAILURE_COVERED)

    async def run_batch(
        context: TaskContext, args: Value, status_mgr: ExecutionStatusManager
    ) -> Value:
        async with child.execute_in_task(
            context, status_mgr, name="WORKFLOW: detail", preset={"input": args.value}
        ) as result:
            assert result.execution_status.status is ExecutionStatus.FAILURE_COVERED
        return args

    root = define_task("batch", "Batch", task_action=run_batch, args_mapping=Value(1))
    command = define_workflow("Batch", root).to_cli("run", "Run")
    assert asyncio.run(command.run(["python", "tool.py"])) == 3
    output = capsys.readouterr().err
    assert "└─ [FAILURE_COVERED] WORKFLOW: detail" in output
    roots = re.findall(r"^\[([A-Z_]+)\] WORKFLOW: (.+)$", output, re.MULTILINE)
    assert len(roots) == 1 and roots[0][0] == "FAILURE_COVERED"
    assert roots[0][1].startswith("Batch:")
    assert output.count("root_status=") == 1
    assert output.splitlines()[-1].endswith("workflow=run root_status=FAILURE_COVERED exit_code=3")


@pytest.mark.parametrize("status", [ExecutionStatus.PENDING, ExecutionStatus.SKIPPED])
def test_zero_code_retains_actual_status(
    status: ExecutionStatus, capsys: pytest.CaptureFixture[str]
) -> None:
    """A zero code does not imply that the root status was SUCCESS."""

    async def mark(context: TaskContext, args: Value, status_mgr: ExecutionStatusManager) -> Value:
        status_mgr.update(status)
        return args

    root = define_task("batch", "Batch", task_action=mark, args_mapping=Value(1))
    command = define_workflow("Batch", root).to_cli("run", "Run")
    assert asyncio.run(command.run(["python", "tool.py"])) == 0
    output = capsys.readouterr().err
    assert output.splitlines()[-1].endswith(f"workflow=run root_status={status.value} exit_code=0")


def test_output_failure_precedes_summary(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Output diagnostics precede the updated code in the summary."""

    def fail_output(*args: object, **kwargs: object) -> None:
        raise OSError("output failed")

    monkeypatch.setattr("lclang.cli.command_execution.write_result", fail_output)
    assert asyncio.run(make_command().run(["python", "run.py"])) == 2
    output = capsys.readouterr().err
    assert "Error in writing command output" in output
    assert output.splitlines()[-1].endswith("workflow=settle root_status=SUCCESS exit_code=2")


def test_summary_logging_isolates_only_ordinary_failures() -> None:
    """Logging faults do not replace the code or swallow control signals."""
    result = WorkflowCliResult(
        CliResultStatus.FAILURE, "", workflow_id="run", root_status="FAILURE"
    )
    logger = Mock(spec=Logger)
    logger.info.side_effect = OSError("log unavailable")
    result.log_summary(logger, 1)
    assert result.result_status is CliResultStatus.FAILURE
    logger.info.side_effect = StopAsyncIteration
    with pytest.raises(StopAsyncIteration):
        result.log_summary(logger, 1)


def test_logger_restore_failure_follows_summary(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Shutdown can fail after the command has submitted its last record."""
    restore = LoggingTakeover.restore

    def fail_restore(takeover: LoggingTakeover) -> None:
        restore(takeover)
        raise OSError("logger restore failed")

    monkeypatch.setattr(LoggingTakeover, "restore", fail_restore)
    assert asyncio.run(make_command().run(["python", "run.py"])) == 2
    output = capsys.readouterr().err
    assert output.count("root_status=") == 1
    assert output.index("workflow=settle root_status=SUCCESS exit_code=0") < output.index(
        "logger restore failed"
    )

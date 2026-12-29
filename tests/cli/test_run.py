"""End-to-end behavioural tests for CLI execution."""

import asyncio
import json
import re
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from lclang.cli import (
    CliConfig,
    CliContext,
    CliEntrance,
    CliResult,
    CliResultStatus,
    Command,
    CommandGroup,
    ParameterDoc,
    cli,
)
from lclang.cli.command_execution import execute_command, write_result
from lclang.cli.command_routing import RouteAction, RouteResult
from lclang.cli.command_runner import script_label_from_args
from lclang.logger import LoggerHandlerConfig
from lclang.logger.logger import Logger

# Static configuration fixture used by the complete invocation case.
STATIC_CONFIG = 'using "child.lclcfg"\nmessage: prefix + suffix\n'
# Static included configuration fixture used by the complete invocation case.
STATIC_CHILD = 'prefix: "hello "\nsuffix: "config"\ntoken!: "config-secret"\n'


def test_complete_run_uses_layers_context_logging_and_cleanup(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A nested command observes static config, lazy overrides, date, and dryrun."""
    observed: dict[str, object] = {}

    @cli.command(
        parameter_docs=[
            ParameterDoc("message", str, True, "Rendered message"),
            ParameterDoc("token", str, True, "Private audit token", masked=True),
        ],
        preset={"preset_value": 2},
    )
    async def show_command(context: CliContext) -> CliResult:
        """Show the configured message.

        :param context: Current invocation.
        :returns: Successful rendered result.
        """
        observed["date"] = context.as_of_date
        observed["dryrun"] = context.dryrun
        observed["message"] = await context.frame.get("message")
        context.logger.info("message=%s", observed["message"])
        return CliResult(CliResultStatus.SUCCESS, str(observed["message"]))

    with TemporaryDirectory() as directory:
        root = Path(directory)
        config_path = root / "root.lclcfg"
        child_path = root / "child.lclcfg"
        config_path.write_text(STATIC_CONFIG, encoding="utf-8")
        child_path.write_text(STATIC_CHILD, encoding="utf-8")
        entrance = CliEntrance(
            CommandGroup("root", "Example", [show_command]),
            "1.2.3",
            CliConfig(LoggerHandlerConfig(file={"app": {"directory": str(root / "logs")}})),
        )
        status = asyncio.run(
            entrance.run(
                [
                    "python",
                    "tool.py",
                    "show",
                    "-c",
                    str(config_path),
                    "-o",
                    "message",
                    'LCL[prefix + "override"]',
                    "-o",
                    "token",
                    "override-secret",
                    "-a",
                    "20260809",
                    "-wif",
                ]
            )
        )
        assert status == 0
        captured = capsys.readouterr()
        assert captured.out == "hello override\n"
        assert "message=hello override" in captured.err
        assert "show_command" in captured.err
        assert observed == {"date": date(2026, 8, 9), "dryrun": True, "message": "hello override"}
        log_text = next((root / "logs").glob("*.log")).read_text(encoding="utf-8")
        assert log_text.startswith("log file: ")
        assert "execution started:\n" in log_text
        assert "==                      show                     ==" in log_text
        match = re.search(r"execution command line: (\[.*\])", log_text)
        assert match is not None
        command_line = json.loads(match.group(1))
        assert command_line == [
            "python",
            "tool.py",
            "show",
            "-c",
            str(config_path),
            "-o",
            "message",
            'LCL[prefix + "override"]',
            "-o",
            "token",
            "*masked*",
            "-a",
            "20260809",
            "-wif",
        ]
        assert "execution config:\n" in log_text
        assert "    message: prefix + 'override'" in log_text
        assert "    prefix : 'hello '" in log_text
        assert "    suffix : 'config'" in log_text
        assert "    token  : (str) *masked*" in log_text
        assert "message=hello override" in log_text
        assert "override-secret" not in log_text
        assert " | args=" not in log_text


def test_help_and_version_short_circuit_execution(capsys: pytest.CaptureFixture[str]) -> None:
    """Built-ins render without calling a command or creating configuration state."""
    called = False

    @cli.command()
    async def work_command(context: CliContext) -> CliResult:
        """Perform work.

        :param context: Current invocation.
        :returns: Successful result.
        """
        nonlocal called
        called = True
        return CliResult(CliResultStatus.SUCCESS, "worked")

    entrance = CliEntrance(CommandGroup("root", "Example", [work_command]), "2.0.0")
    assert asyncio.run(entrance.run(["python", "tool.py", "-v"])) == 0
    assert asyncio.run(entrance.run(["python", "tool.py", "work", "--help"])) == 0
    assert called is False
    output = capsys.readouterr().out
    assert "tool.py 2.0.0" in output
    assert "Usage: tool.py work" in output


def make_result_entrance(status: CliResultStatus, description: str) -> CliEntrance:
    """Return an entrance whose handler emits one selected result.

    :param status: Handler result status.
    :param description: Handler result text.
    :returns: Reusable single-command entrance.
    """

    @cli.command(name="result")
    async def result_handler(context: CliContext) -> CliResult:
        """Return the selected result.

        :param context: Current invocation.
        :returns: Captured result value.
        """
        del context
        return CliResult(status, description)

    return CliEntrance(CommandGroup("root", "Results", [result_handler]))


@pytest.mark.parametrize(
    "status, description, expected_out, expected_err",
    [
        (CliResultStatus.SUCCESS, "ok", "ok\n", ""),
        (CliResultStatus.FAILURE, "failed", "", "failed\n"),
        (CliResultStatus.EXCEPTION, "exception", "", "exception\n"),
        (CliResultStatus.SUCCESS, "", "", ""),
    ],
)
def test_result_statuses_map_to_output_and_exit(
    status: CliResultStatus,
    description: str,
    expected_out: str,
    expected_err: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each explicit result status has deterministic output and integer mapping."""
    entrance = make_result_entrance(status, description)
    assert asyncio.run(entrance.run(["python", "tool.py", "result"])) == int(status)
    captured = capsys.readouterr()
    assert captured.out == expected_out
    assert captured.err == expected_err


def test_application_info_and_verbose_debug_logs_print_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Console logging is independent from the configured file threshold."""

    @cli.command(name="logged")
    async def logged_handler(context: CliContext) -> CliResult:
        """Write one record at each terminal-visible level.

        :param context: Current invocation.
        :returns: Empty successful result.
        """
        context.logger.debug("debug message")
        context.logger.info("info message")
        context.logger.warning("warning message")
        context.logger.error("error message")
        return CliResult.success("")

    with TemporaryDirectory() as directory:
        for log_dir in (None, directory):
            entrance = CliEntrance(
                CommandGroup("root", "Logging", [logged_handler]),
                cli_config=CliConfig(
                    LoggerHandlerConfig(
                        file=(
                            {}
                            if log_dir is None
                            else {"app": {"directory": log_dir, "level": "ERROR"}}
                        )
                    )
                ),
            )
            assert asyncio.run(entrance.run(["python", "tool.py", "logged"])) == 0
            captured = capsys.readouterr()
            assert " | INFO  | " in captured.err
            assert " | WARN  | " in captured.err
            assert " | info message" in captured.err
            assert " | warning message" in captured.err
            assert " | ERROR | " in captured.err
            assert " | error message" in captured.err

            assert asyncio.run(entrance.run(["python", "tool.py", "logged", "--verbose"])) == 0
            captured = capsys.readouterr()
            assert " | DEBUG | " in captured.err
            assert " | debug message" in captured.err
            assert " | info message" in captured.err
            assert " | warning message" in captured.err
            assert " | error message" in captured.err
        file_logs = [path.read_text(encoding="utf-8") for path in Path(directory).glob("*.log")]
        assert len(file_logs) == 2
        assert any("debug message" in text for text in file_logs)
        assert any("debug message" not in text for text in file_logs)


def test_handler_exception_wrong_result_and_setup_failures_return_two(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Ordinary handler and framework failures never escape the async boundary."""

    @cli.command(name="boom")
    async def boom_handler(context: CliContext) -> CliResult:
        """Raise an ordinary handler failure.

        :param context: Current invocation.
        :returns: No result because execution fails.
        :raises RuntimeError: Always.
        """
        del context
        raise RuntimeError("boom")

    @cli.command(name="wrong")
    async def wrong_handler(context: CliContext) -> CliResult:
        """Return an invalid runtime value.

        :param context: Current invocation.
        :returns: Deliberately invalid value at runtime.
        """
        del context
        return 1  # type: ignore[return-value]

    @cli.command(
        name="required",
        parameter_docs=[ParameterDoc("needed", str, True, "needed")],
    )
    async def required_handler(context: CliContext) -> CliResult:
        """Return an unreachable result.

        :param context: Current invocation.
        :returns: Unreachable result.
        """
        del context
        return CliResult(CliResultStatus.SUCCESS, "")

    entrance = CliEntrance(
        CommandGroup("root", "Failures", [boom_handler, wrong_handler, required_handler])
    )
    assert asyncio.run(entrance.run(["python", "tool.py", "boom"])) == 2
    assert asyncio.run(entrance.run(["python", "tool.py", "wrong"])) == 2
    assert asyncio.run(entrance.run(["python", "tool.py", "required"])) == 2
    assert asyncio.run(entrance.run(["python", "tool.py", "boom", "-c", "missing.lclcfg"])) == 2
    errors = capsys.readouterr().err
    assert "boom" in errors
    assert "must return CliResult" in errors
    assert "missing required parameter" in errors
    assert "[LCL321711:" in errors


def test_routing_usage_and_direct_command_paths(capsys: pytest.CaptureFixture[str]) -> None:
    """Missing routes, scoped help, invalid version, and direct runs are mapped."""
    entrance = make_result_entrance(CliResultStatus.SUCCESS, "direct")
    command = entrance.command_group.commands[0]
    assert isinstance(command, Command)
    assert asyncio.run(entrance.run(["python", "tool.py"])) == 2
    assert asyncio.run(entrance.run(["python", "tool.py", "unknown"])) == 2
    assert asyncio.run(entrance.run(["python", "tool.py", "-v", "extra"])) == 2
    assert asyncio.run(entrance.run(["python", "tool.py", "-h"])) == 0
    assert asyncio.run(command.run(["python", "tool.py", "result"])) == 0
    assert asyncio.run(command.run(["python", "tool.py", "--help"])) == 0
    assert asyncio.run(command.run(["python", "tool", "result"])) == 2
    captured = capsys.readouterr()
    assert "direct" in captured.out
    assert "missing command" in captured.err
    assert "unknown command" in captured.err
    assert ".py" in captured.err


def test_low_level_result_writer_and_internal_params_guard(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Result logging can be suppressed and internal type mismatch is converted."""
    logger = __import__("logging").Logger("writer")
    handler = __import__("logging").NullHandler()
    logger.addHandler(handler)
    handle = Logger(logger.name, "", 0)
    with caplog.at_level(__import__("logging").INFO):
        write_result(CliResult(CliResultStatus.SUCCESS, "quiet"), handle, log_result=False)
    assert caplog.records == []
    write_result(CliResult(CliResultStatus.FAILURE, "low"), handle, log_result=False)
    command = make_result_entrance(CliResultStatus.SUCCESS, "").command_group.commands[0]
    assert isinstance(command, Command)
    assert asyncio.run(execute_command(command, object(), CliConfig())) == 2
    handler.close()
    captured = capsys.readouterr()
    assert captured.out == "quiet\n"
    errors = captured.err
    assert "low" in errors
    assert "CLI parameters must be CliParams" in errors
    assert script_label_from_args(["python", "folder/tool.py"]) == "tool.py"
    assert script_label_from_args(["python", r"folder\tool.py"]) == "tool.py"
    assert script_label_from_args(None) == "script.py"


def test_invalid_logger_configuration_reports_the_rejected_format(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Logger setup failure produces an invocation diagnostic."""
    entrance = make_result_entrance(CliResultStatus.SUCCESS, "ok")
    assert (
        asyncio.run(entrance.run(["python", "tool.py", "result", "-o", "logger.format", "bad"]))
        == 2
    )
    errors = capsys.readouterr().err
    assert "format" in errors


def test_frame_close_failure_replaces_command_success(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed resource close prevents the success result from reaching stdout."""
    entrance = make_result_entrance(CliResultStatus.SUCCESS, "ok")

    async def fail_close(self: object) -> None:
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr("lclang.cli.frame_binding.FrameStack.close", fail_close)
    assert asyncio.run(entrance.run(["python", "tool.py", "result"])) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    errors = captured.err
    assert "cleanup failed" in errors


def test_result_write_failure_reaches_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report output errors through the fallback diagnostic path."""
    entrance = make_result_entrance(CliResultStatus.SUCCESS, "ok")

    def fail_output(*args: object, **kwargs: object) -> None:
        raise OSError("output failed")

    monkeypatch.setattr("lclang.cli.command_execution.write_result", fail_output)
    assert asyncio.run(entrance.run(["python", "tool.py", "result"])) == 2
    assert "output failed" in capsys.readouterr().err


def test_missing_selected_command_reports_the_invalid_route(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An invalid command route produces a specific diagnostic."""
    entrance = make_result_entrance(CliResultStatus.SUCCESS, "ok")

    def empty_route(root: object, tokens: object) -> RouteResult:
        return RouteResult(RouteAction.COMMAND, root, None, (), ())  # type: ignore[arg-type]

    monkeypatch.setattr("lclang.cli.command_runner.route_command", empty_route)
    assert asyncio.run(entrance.run(["python", "tool.py", "result"])) == 2
    errors = capsys.readouterr().err
    assert "route did not select" in errors


def test_invalid_script_name_reports_the_required_suffix(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Reject the missing script suffix before executing the selected command."""
    entrance = make_result_entrance(CliResultStatus.SUCCESS, "ok")
    assert asyncio.run(entrance.run(["python", "tool", "result"])) == 2
    errors = capsys.readouterr().err
    assert ".py" in errors


def test_process_control_exception_propagates_after_cleanup() -> None:
    """KeyboardInterrupt is not converted into an ordinary CLI result."""

    @cli.command(name="interrupt")
    async def interrupt_handler(context: CliContext) -> CliResult:
        """Raise a process-control exception.

        :param context: Current invocation.
        :returns: No result because execution is interrupted.
        :raises KeyboardInterrupt: Always.
        """
        del context
        raise KeyboardInterrupt

    entrance = CliEntrance(CommandGroup("root", "Interrupt", [interrupt_handler]))
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(entrance.run(["python", "tool.py", "interrupt"]))

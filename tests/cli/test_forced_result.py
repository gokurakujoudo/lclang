"""Strict RESULT parsing follows the built-in handlers and effective masks."""

from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from lclang.cli import (
    CliConfig,
    CliContext,
    CliEntrance,
    CliParams,
    CliResult,
    Command,
    CommandGroup,
    ParameterDoc,
    cli,
)
from lclang.cli.builtin_command import eval_lcl_command, parse_lcl_command
from lclang.cli.frame_binding import build_binding
from lclang.error import CliErrorCode, LclCliUsageError, LclSyntaxError

ARGV = ("python", "tool.py")
MALFORMED = "LCL[private_name +]"
OPTIONS = ("-o", "RESULT", MALFORMED, "-o", "FORCE")
MASKED_CONFIG = "RESULT!: 'config value'\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["parse_lcl", "eval_lcl"])
async def test_application_command_keeps_literal_fallback(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A built-in name leaves both overrides available to the application."""

    @cli.command(name=name)
    async def custom(context: CliContext) -> CliResult:
        assert await context.frame.get("FORCE") is True
        return CliResult.success(str(await context.frame.get("RESULT")))

    group = CommandGroup("root", "Root", [CommandGroup("tools", "Tools", [custom])])
    assert await custom.run([*ARGV, *OPTIONS]) == 0
    assert await CliEntrance(group).run([*ARGV, "tools", name, *OPTIONS]) == 0
    assert capsys.readouterr().out == f"{MALFORMED}\n{MALFORMED}\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("command", [parse_lcl_command, eval_lcl_command])
async def test_renamed_nested_builtin_keeps_strict_parsing(
    command: Command, capsys: pytest.CaptureFixture[str]
) -> None:
    """Routing and entrance presets preserve the handler's strict parsing rule."""
    renamed = replace(command, name="show")
    group = CommandGroup("root", "Root", [CommandGroup("tools", "Tools", [renamed])])
    entrance = CliEntrance(group, lcl_mixin={"RESULT!": "entrance value"})
    assert await entrance.run([*ARGV, "tools", "show", *OPTIONS]) == 2
    assert_masked_diagnostic(capsys)


def assert_masked_diagnostic(capsys: pytest.CaptureFixture[str]) -> None:
    """Check both CLI streams, including any rendered parser cause."""
    output = capsys.readouterr()
    assert output.out == ""
    assert "RESULT=*masked*" in output.err
    assert "private_name" not in output.err


@pytest.mark.asyncio
@pytest.mark.parametrize("default", [None, "default value"])
async def test_declared_mask_applies_before_strict_parsing(
    default: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    """An override inherits the declaration's mask even without a default."""
    result = ParameterDoc("RESULT!", object, True, "Result", default=default)
    command = replace(eval_lcl_command, parameter_docs=[result])
    assert await command.run([*ARGV, "--verbose", *OPTIONS]) == 2
    assert_masked_diagnostic(capsys)


@pytest.mark.asyncio
async def test_strict_parsing_inherits_preset_and_config_masks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Replacing a masked value with an unmarked override keeps its mask."""
    command = replace(parse_lcl_command, preset={"RESULT!": "preset value"})
    assert await command.run([*ARGV, *OPTIONS]) == 2
    assert_masked_diagnostic(capsys)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "masked.lclcfg"
        path.write_text(MASKED_CONFIG, encoding="utf-8")
        assert await parse_lcl_command.run([*ARGV, "-c", str(path), *OPTIONS]) == 2
        assert_masked_diagnostic(capsys)


@pytest.mark.asyncio
async def test_masked_usage_error_retains_the_original_syntax_error() -> None:
    """Python callers can inspect the parser's source without exposing it in diagnostics."""
    params = CliParams(
        "python",
        ("eval_lcl",),
        date(2026, 8, 9),
        False,
        None,
        {"RESULT!": MALFORMED, "FORCE": True},
    )
    with pytest.raises(LclCliUsageError) as caught:
        await build_binding(eval_lcl_command, params, CliConfig())
    assert caught.value.code == CliErrorCode.E33_FORCED_RESULT_PARSE_FAILED
    assert "private_name" not in str(caught.value)
    cause = caught.value.__cause__
    assert isinstance(cause, LclSyntaxError)
    assert "private_name" not in str(cause)
    assert cause.span is not None and cause.span.snapshot is not None
    assert cause.span.snapshot.text == "private_name +"

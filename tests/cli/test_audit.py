"""Behavioural tests for the readable CLI audit preamble."""

import asyncio
import io
import logging
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

from lclang.cli import CliConfig, CliContext, CliParams, CliResult, ParameterDoc, cli
from lclang.cli.frame_binding import build_binding
from lclang.cli.invocation_audit import (
    emit_execution_start,
    execution_config,
    normalized_argv,
    selected_binding,
)
from lclang.cli.option_parser import parse_cli_params, split_argv
from lclang.error import CliErrorCode, LclCliError
from lclang.lang import define_frame, define_module
from lclang.lang.runtime import VariableInspectionStatus
from lclang.logger import LoggerHandlerConfig


@cli.command(
    parameter_docs=(
        ParameterDoc("message", str, True, "Message"),
        ParameterDoc("token", str, True, "Token", masked=True),
    )
)
async def audit_command(context: CliContext) -> CliResult:
    """Return without evaluating the audit fixture.

    :param context: Current invocation.
    :returns: Empty successful result.
    """
    del context
    return CliResult.success("")


def test_audit_preamble_is_readable_redacted_and_non_evaluating() -> None:
    """Raw argv, winning definitions, host values, and masks render without lookup."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        config_path = root / "audit.lclcfg"
        config_path.write_text(
            'prefix: "hello "\n'
            "group.value: 1\n"
            'message: prefix + "config"\n'
            'stored!: "file-secret"\n'
            'token!: "config-secret"\n',
            encoding="utf-8",
        )
        raw_argv = (
            "python",
            "tool.py",
            "audit",
            "-o",
            "token",
            "cli-secret",
            "-c",
            str(config_path),
            "-o",
            "message",
            'LCL[prefix + "override"]',
            "-wif",
        )
        params = CliParams(
            "python",
            ("audit",),
            date(2026, 8, 29),
            True,
            str(config_path),
            {"token": "cli-secret", "message": 'LCL[prefix + "override"]'},
            raw_argv=raw_argv,
            script_path="tool.py",
        )
        binding = asyncio.run(build_binding(audit_command, params, CliConfig()))
        stream = io.StringIO()
        logger = logging.Logger("audit-test", logging.INFO)
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        try:
            emit_execution_start(
                logger,
                params,
                binding.frame,
                binding.execution_config_names,
            )
            assert (
                binding.frame.inspect_variable("message").status
                is VariableInspectionStatus.NOT_EVALUATED
            )
            assert selected_binding(binding.frame, "group") is None
            assert selected_binding(binding.frame, "absent") is None
        finally:
            handler.close()
            asyncio.run(binding.stack.close())

    messages = stream.getvalue().splitlines()
    assert messages[:2] == [
        "execution started:",
        "===================================================",
    ]
    assert "==                     audit                     ==" in messages
    assert "==             As-of Date: 2026-08-29            ==" in messages
    assert "==                Dryrun Mode: ON                ==" in messages
    assert "==               Verbose Mode: OFF               ==" in messages
    command_line = next(line for line in messages if line.startswith("execution command line:"))
    assert '"-o", "token", "*masked*", "-c"' in command_line
    assert '"-wif"' in command_line
    assert "cli-secret" not in stream.getvalue()
    config_at = messages.index("execution config:")
    assert messages[config_at + 1 :] == [
        "    group.value: 1",
        "    message    : prefix + 'override'",
        "    prefix     : 'hello '",
        "    stored     : *masked*",
        "    token      : (str) *masked*",
    ]


def test_default_log_format_does_not_render_logging_args() -> None:
    """The public default ends with the rendered message."""
    config = LoggerHandlerConfig()
    assert "%(args)" not in config.format


def test_manual_params_reconstruct_a_redacted_argv_fallback() -> None:
    """Legacy manually constructed params retain deterministic audit argv."""
    params = CliParams(
        "python",
        ("run",),
        date(2026, 8, 29),
        True,
        "settings.lclcfg",
        {"token": "secret", "enabled": True},
        True,
        script_path="tool.py",
    )
    frame = define_frame(preset={"token!": "secret"})
    try:
        assert normalized_argv(params, frame) == [
            "python",
            "tool.py",
            "run",
            "--config",
            "settings.lclcfg",
            "--override",
            "token",
            "*masked*",
            "--override",
            "enabled",
            "--as-of",
            "20260829",
            "--dryrun",
            "--verbose",
        ]
    finally:
        asyncio.run(frame.close())


def test_plain_params_omit_optional_canonical_tokens() -> None:
    """A manually built quiet invocation has no synthetic config or flag tokens."""
    params = CliParams("python", ("run",), date(2026, 9, 8), False, None, {})
    frame = define_frame()
    try:
        assert normalized_argv(params, frame) == [
            "python",
            "script.py",
            "run",
            "--as-of",
            "20260908",
        ]
    finally:
        asyncio.run(frame.close())


@pytest.mark.asyncio
@pytest.mark.parametrize("first,last", [("token!", "token"), ("token", "token!")])
async def test_override_offsets_come_from_the_option_parser(first: str, last: str) -> None:
    """A config value spelling -o cannot shift later overrides or reveal either secret."""
    prefix = ["python", "tool.py", "admin", "run", "-c", "-o"]
    raw = [
        *prefix,
        "-o",
        first,
        "first-secret",
        "--override",
        "switch",
        "-o",
        "literal",
        "--verbose",
        "--override",
        last,
        "last-secret",
    ]
    parts = split_argv(raw)
    params = parse_cli_params(parts, ("admin", "run"), parts.tokens[2:])
    assert params.overrides == {"token": "last-secret", "switch": True, "literal": "--verbose"}
    assert params.masked_names == {"token"}
    assert not params.verbose
    async with define_frame() as frame:
        assert normalized_argv(params, frame) == [
            *prefix,
            "-o",
            first,
            "*masked*",
            "--override",
            "switch",
            "-o",
            "literal",
            "--verbose",
            "--override",
            last,
            "*masked*",
        ]


@pytest.mark.asyncio
async def test_direct_command_masks_every_occurrence_from_frame() -> None:
    """A direct invocation may omit its routed command and use option tokens as values."""
    parts = split_argv(["python", "tool.py", "-o", "token", "--config", "-o", "token", "last"])
    params = parse_cli_params(parts, ("run",), parts.tokens)
    async with define_frame(preset={"token!": "base"}) as frame:
        assert normalized_argv(params, frame) == [
            "python",
            "tool.py",
            "-o",
            "token",
            "*masked*",
            "-o",
            "token",
            "*masked*",
        ]


@pytest.mark.asyncio
async def test_unrelated_route_tokens_cannot_supply_override_positions() -> None:
    """A mismatched path cannot place an unrelated token in a parser-owned slot."""
    parts = split_argv(["python", "tool.py", "other", "-o", "token", "decoy"])
    params = parse_cli_params(parts, ("run",), ("-o", "token!", "secret"))
    async with define_frame() as frame:
        argv = normalized_argv(params, frame)
        assert argv[:6] == ["python", "tool.py", "run", "--override", "token", "*masked*"]
        assert "secret" not in argv and "decoy" not in argv


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tail",
    [
        ("-c", "-o", "-o", "token", "secret"),
        ("-o", "token", "secret", "-o", "other", "unexpected"),
        ("--config", "decoy", "--unknown"),
        ("-o", "public", "secret", "-o", "public", "shown"),
        ("-o", "token", "secret", "-a", "20201111"),
    ],
)
async def test_manual_argv_disagreement_uses_only_validated_fields(tail: tuple[str, ...]) -> None:
    """Replacing parsed arguments discards old positions and excludes untrusted tokens."""
    parts = split_argv(["python", "tool.py", "run", "-o", "public", "shown", "-a", "20260829"])
    params = parse_cli_params(parts, ("run",), parts.tokens[1:])
    changed = replace(params, raw_argv=("python", "tool.py", "run", *tail))
    async with define_frame() as frame:
        assert normalized_argv(changed, frame) == [
            "python",
            "tool.py",
            "run",
            "--override",
            "public",
            "shown",
            "--as-of",
            "20260829",
        ]


@pytest.mark.asyncio
async def test_manual_reconstruction_never_drops_an_explicit_mask() -> None:
    """A repeated override has no one-to-one layout, but its earlier mask still applies."""
    params = CliParams(
        "python",
        ("run",),
        date(2026, 8, 29),
        False,
        None,
        {"token": "secret"},
        raw_argv=("python", "script.py", "run", "-o", "token!", "first", "-o", "token", "secret"),
    )
    async with define_frame() as frame:
        assert normalized_argv(params, frame) == [
            "python",
            "script.py",
            "run",
            "--override",
            "token",
            "*masked*",
            "--as-of",
            "20260829",
        ]


@pytest.mark.asyncio
async def test_configuration_alignment_reads_each_name_once_without_formatting_secrets() -> None:
    """Align already protected text across owner layers and omit missing names."""
    attempts: list[str] = []

    class Secret:
        def __repr__(self) -> str:
            attempts.append("repr")
            raise AssertionError("masked repr")

    async with (
        define_frame(define_module("parent", {"x": "1", "配置": "2"})) as parent,
        parent.derive(define_module("child", {"x": "1 / 0"}), values={"token!": Secret()}) as child,
    ):
        names = ("very_long_absent", "x", "配置", "token")
        with patch("lclang.cli.invocation_audit.selected_binding", wraps=selected_binding) as read:
            assert execution_config(child, names) == (
                "execution config:\n    x    : 1 / 0\n    配置   : 2\n    token: (Secret) *masked*"
            )
            assert [call.args[1] for call in read.call_args_list] == list(names)
        assert not attempts
        assert child.inspect_variable("x").status is VariableInspectionStatus.NOT_EVALUATED
        assert execution_config(child, ()) == "execution config:"
        with patch("lclang.cli.invocation_audit.selected_binding", return_value="first\nnext"):
            assert execution_config(child, ("row",)) == "execution config:\n    row: first\nnext"
        cause = ValueError("lookup failed")
        with (
            patch("lclang.cli.invocation_audit.find_scoped_binding", side_effect=cause),
            pytest.raises(LclCliError) as caught,
        ):
            execution_config(child, ("row",))
        assert caught.value.code == CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE
        assert caught.value.__cause__ is cause

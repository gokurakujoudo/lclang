"""CLI override partitioning for loader and runtime Frame layers.

Defines ``forced_override_expression``, ``partition_overrides``, ``require_forced_result``.
"""

from __future__ import annotations

from typing import cast

from lclang.cli import builtin_command
from lclang.cli.cli_models import CliParams
from lclang.cli.command_definition import CommandHandler
from lclang.cli.option_parser import lazy_override_expression
from lclang.error import CliErrorCode, LclCliError, LclCliUsageError, LclSyntaxError
from lclang.error.operation_guard import guard_failure
from lclang.error.verbose_diagnostic import internal_masked_scope
from lclang.lang import parse_expression
from lclang.lang.ast import LclAstNode
from lclang.lang.common.identifiers import SourceName
from lclang.lang.common.source_location import SourceOrigin, SourceSpan
from lclang.lang.runtime import Frame


@guard_failure(LclCliError, CliErrorCode.E33_CLI_OVERRIDE_NATIVE_FAILURE)
def forced_override_expression(value: str, *, masked: bool = False) -> LclAstNode | None:
    """Strictly parse an exact marked RESULT override.

    :param value: Exact raw RESULT token.
    :param masked: Whether the diagnostic excerpt must be redacted.
    :returns: Parsed expression, or ``None`` when *value* is not marked.
    :raises LclCliUsageError: If an exact marker contains invalid LCL.
    """
    if not value.startswith("LCL[") or not value.endswith("]"):
        return None
    try:
        return parse_expression(
            value[4:-1],
            origin=SourceOrigin(SourceName("RESULT")),
        )
    except LclSyntaxError as error:
        span = cast(SourceSpan, error.span)
        start = 4 + span.start.offset
        end = max(start + 1, 4 + span.end.offset)
        if masked:
            excerpt = "RESULT=*masked*"
        else:
            token = f"RESULT={value}"
            underline = " " * (len("RESULT=") + start) + "^" * (end - start)
            excerpt = f"{token}\n{underline}"
        converted = LclCliUsageError(
            f"forced RESULT parse failed\n{excerpt}",
            code=CliErrorCode.E33_FORCED_RESULT_PARSE_FAILED,
        )
        converted.masked = False  # The excerpt above is already redacted before formatting.
        raise converted from error


@guard_failure(LclCliError, CliErrorCode.E33_CLI_OVERRIDE_NATIVE_FAILURE)
def partition_overrides(
    params: CliParams,
) -> tuple[dict[str, LclAstNode], dict[str, object]]:
    """Split raw CLI overrides into lazy definitions and literal values.

    :param params: Parsed invocation parameters.
    :returns: Definition and literal dictionaries.
    """
    definitions: dict[str, LclAstNode] = {}
    values: dict[str, object] = {}
    for name, value in params.overrides.items():
        if isinstance(value, bool):
            values[name] = value
            continue
        masked = name in params.masked_names
        with internal_masked_scope(masked):
            expression = lazy_override_expression(value)
        if expression is None:
            values[name] = value
        else:
            definitions[name] = expression
    return definitions, values


@guard_failure(LclCliError, CliErrorCode.E33_CLI_OVERRIDE_NATIVE_FAILURE)
def require_forced_result(
    handler: CommandHandler,
    params: CliParams,
    definitions: dict[str, LclAstNode],
    runtime: Frame,
) -> None:
    """Validate a literal RESULT when a built-in expression handler receives bare FORCE.

    :param handler: Selected handler, preserved when a command is renamed or nested.
    :param params: Parsed invocation parameters.
    :param definitions: Already parsed override definitions.
    :param runtime: Handler Frame with all inherited and declared masks applied.
    :returns: ``None`` if the check passes or does not apply.
    :raises LclCliUsageError: If an exact RESULT marker contains invalid LCL.
    """
    if params.overrides.get("FORCE") is not True:
        return
    if (
        handler is not builtin_command.parse_lcl_command.handler
        and handler is not builtin_command.eval_lcl_command.handler
    ):
        return
    value = params.overrides.get("RESULT")
    if not isinstance(value, str) or "RESULT" in definitions:
        return
    masked = runtime.is_masked("RESULT")
    with internal_masked_scope(masked):
        forced_override_expression(value, masked=masked)

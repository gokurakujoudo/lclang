"""Readable non-evaluating CLI audit rendering.

Defines ``redacted_overrides``, ``canonical_argv``, ``match_manual_options``, ``normalized_argv``,
``selected_binding``, ``execution_config``, ``execution_banner``, ``emit_execution_start``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import replace

from lclang.cli.cli_models import CliParams, ParsedCommonOptions
from lclang.cli.option_parser import parse_common_options
from lclang.error import CliErrorCode, LclCliError, LclCliUsageError
from lclang.error.operation_guard import guard_failure
from lclang.error.verbose_diagnostic import internal_render_value
from lclang.lang.engine.printer import to_source
from lclang.lang.runtime import Frame
from lclang.lang.runtime.frame.binding_lookup import find_scoped_binding
from lclang.logger import Logger
from lclang.logger.record_formatter import FILE_ONLY_ATTRIBUTE
from lclang.utils.binding_mask import MASKED_VALUE
from lclang.utils.value_representation import align_repr_fields

# Characters; the existing execution-banner layout fixes 51 for compact centered
# headings independent of the terminal width.
EXECUTION_BANNER_WIDTH = 51
# Characters; subtract both two-character borders from the chosen banner width.
EXECUTION_BANNER_INTERIOR = EXECUTION_BANNER_WIDTH - 4
# LogRecord attribute marking mandatory CLI audit preamble records.
AUDIT_RECORD_ATTRIBUTE = "lclang_audit_record"


@guard_failure(LclCliError, CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE)
def redacted_overrides(params: CliParams, frame: Frame) -> dict[str, str | bool]:
    """Return invocation overrides with exact-name secrets hidden.

    :param params: Parsed invocation values.
    :param frame: Effective invocation Frame carrying sticky mask metadata.
    :returns: Fresh override mapping safe for lclang-owned audit logs.
    """
    return {
        name: MASKED_VALUE if name in params.masked_names or frame.is_masked(name) else value
        for name, value in params.overrides.items()
    }


@guard_failure(LclCliError, CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE)
def canonical_argv(params: CliParams, frame: Frame) -> list[str]:
    """Build deterministic argv when exact original tokens are unavailable.

    :param params: Parsed invocation values.
    :param frame: Effective invocation Frame carrying sticky mask metadata.
    :returns: Canonical redacted argv tokens.
    """
    values = [params.executable_path, params.script_path, *params.command]
    if params.config_file_path is not None:
        values.extend(("--config", params.config_file_path))
    safe_overrides = redacted_overrides(params, frame)
    for name, value in safe_overrides.items():
        values.extend(("--override", name))
        if params.overrides[name] is not True:
            values.append(str(value))
    values.extend(("--as-of", params.as_of_date.strftime("%Y%m%d")))
    if params.dryrun:
        values.append("--dryrun")
    if params.verbose:
        values.append("--verbose")
    return values


@guard_failure(LclCliError, CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE)
def match_manual_options(
    params: CliParams, argv: Sequence[str]
) -> tuple[ParsedCommonOptions | None, frozenset[str]]:
    """Recover positions only for a one-to-one match with hand-built parameters.

    :param params: Invocation without a parser-owned layout.
    :param argv: Detached raw argument tokens.
    :returns: Matching options or ``None``, plus every known mask even on a mismatch.
    """
    prefix = (params.executable_path, params.script_path, *params.command)
    if argv[: len(prefix)] != prefix:
        return None, params.masked_names
    try:
        parsed = parse_common_options(argv[len(prefix) :])
    except LclCliUsageError:
        return None, params.masked_names
    masks = params.masked_names | parsed.masked_names
    if (
        parsed.help_requested
        or parsed.config_path != params.config_file_path
        or parsed.overrides != params.overrides
        or len(parsed.override_positions) != len(params.overrides)
        or parsed.dryrun != params.dryrun
        or parsed.verbose != params.verbose
        or parsed.as_of_text not in (None, params.as_of_date.strftime("%Y%m%d"))
    ):
        return None, masks
    return parsed, masks


@guard_failure(LclCliError, CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE)
def normalized_argv(params: CliParams, frame: Frame) -> list[str]:
    """Return exact-order argv with masked override values redacted.

    :param params: Parsed invocation values.
    :param frame: Effective invocation Frame carrying sticky mask metadata.
    :returns: Redacted original tokens or a canonical fallback.
    """
    if params.raw_argv is None:
        return canonical_argv(params, frame)
    positions = params.override_positions
    masks = params.masked_names
    if positions is None:
        parsed, masks = match_manual_options(params, params.raw_argv)
        if parsed is None:
            return canonical_argv(replace(params, masked_names=masks), frame)
        positions = parsed.override_positions
    values = list(params.raw_argv)
    for name, value_index in positions:
        if value_index is not None and (name in masks or frame.is_masked(name)):
            values[value_index] = MASKED_VALUE
    return values


@guard_failure(LclCliError, CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE)
def selected_binding(frame: Frame, name: str) -> str | None:
    """Render one selected binding without evaluating it.

    :param frame: Effective invocation Frame.
    :param name: Candidate command or configuration name.
    :returns: Definition source, typed host value, or ``None`` when absent.
    """
    owner, kind = find_scoped_binding(frame, name)
    if owner is None or kind == "proxy":
        return None
    masked = frame.is_masked(name)
    if name in owner.module.definitions:
        return MASKED_VALUE if masked else to_source(owner.module.definitions[name])
    value = owner.values[name]
    if masked:
        return f"({type(value).__name__}) {MASKED_VALUE}"
    return internal_render_value(value)


@guard_failure(LclCliError, CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE)
def execution_config(frame: Frame, names: tuple[str, ...]) -> str:
    """Render aligned winner-only command and file configuration.

    :param frame: Effective invocation Frame.
    :param names: Sorted candidate audit names.
    :returns: One multi-line execution configuration record.
    """
    rows = align_repr_fields(
        (name, value) for name in names if (value := selected_binding(frame, name)) is not None
    )
    if not rows:
        return "execution config:"
    return "execution config:\n    " + "\n    ".join(rows)


@guard_failure(LclCliError, CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE)
def execution_banner(params: CliParams) -> str:
    """Render the fixed-width centered invocation banner.

    :param params: Parsed invocation values.
    :returns: Multi-line banner following the audit heading.
    """
    border = "=" * EXECUTION_BANNER_WIDTH
    command = ".".join(params.command)
    values = (
        command,
        f"As-of Date: {params.as_of_date.isoformat()}",
        f"Dryrun Mode: {'ON' if params.dryrun else 'OFF'}",
        f"Verbose Mode: {'ON' if params.verbose else 'OFF'}",
    )
    rows = [f"=={value.center(EXECUTION_BANNER_INTERIOR)}==" for value in values]
    return "execution started:\n" + "\n".join((border, *rows, border))


@guard_failure(LclCliError, CliErrorCode.E51_COMMAND_EXECUTION_NATIVE_FAILURE)
def emit_execution_start(
    logger: logging.Logger | Logger,
    params: CliParams,
    frame: Frame,
    names: tuple[str, ...],
) -> None:
    """Write the execution banner, redacted argv and lazy configuration.

    :param logger: Invocation logger receiving audit records.
    :param params: Parsed invocation values.
    :param frame: Effective invocation Frame.
    :param names: Candidate execution configuration names.
    """
    extra = {AUDIT_RECORD_ATTRIBUTE: True, FILE_ONLY_ATTRIBUTE: True}
    logger.info(execution_banner(params), extra=extra)
    argv = json.dumps(normalized_argv(params, frame), ensure_ascii=False)
    logger.info(f"execution command line: {argv}", extra=extra)
    logger.info(execution_config(frame, names), extra=extra)

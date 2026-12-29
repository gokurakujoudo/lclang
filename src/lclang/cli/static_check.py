"""Check source from the module command without starting an invocation Frame.

Defines ``CHECK_HELP``, ``RESERVED_OPTIONS``, ``report_issues`` and ``run_check``.
"""

import sys
from collections.abc import Sequence
from pathlib import Path

from lclang.cli.cli_models import CliResultStatus
from lclang.cli.option_parser import (
    DRYRUN_OPTIONS,
    HELP_OPTIONS,
    ONE_VALUE_OPTIONS,
    OVERRIDE_OPTIONS,
    VERSION_OPTIONS,
)
from lclang.config import analyze_config
from lclang.config.file_resolver import read_file_source
from lclang.error import (
    AnalysisDiagnostic,
    CliErrorCode,
    ConfigurationErrorCode,
    LanguageErrorCode,
    LclError,
    get_error_code_path,
)
from lclang.lang.analysis import analyze_expression

# These unitless command spellings belong to the runtime parser. Reject them
# in the source slot so a missing operand cannot consume the next option.
RESERVED_OPTIONS = (
    ONE_VALUE_OPTIONS | OVERRIDE_OPTIONS | HELP_OPTIONS | DRYRUN_OPTIONS | VERSION_OPTIONS
)

# This module-only help uses the checker's two input forms. The general command
# help advertises runtime options that would allow configuration to run.
CHECK_HELP = """Usage: python -m lclang.cli check_lcl --expression TEXT
       python -m lclang.cli check_lcl --config FILE.lclcfg

Check one expression or UTF-8 configuration file without evaluation.
Pass raw expression text such as "40 + 2". Only the named file is read.
Put parentheses around expressions that could be mistaken for options.
Missing host names and unresolved imports leave part of the input unchecked.

Checks write diagnostics to stderr and leave stdout empty.
Exit 0 for no definite errors, 1 for errors, 2 for usage or input failures.
Use -h or --help to display this help.

Other module commands:
  eval_lcl -o RESULT "40 + 2"       Print literal text.
  eval_lcl -o RESULT "LCL[40 + 2]"  Evaluate the expression.
  eval_lcl --verbose -o RESULT "LCL[1 +]" -o FORCE
      Reject malformed marked text. Place --verbose before a bare -o FORCE.
  parse_lcl -o RESULT "LCL[1 / 0]" -o EVAL
      Run the expression. Printing a failure tree can still return 0."""


def report_issues(label: str, issues: Sequence[AnalysisDiagnostic]) -> int:
    """Report definite problems separately from gaps in host information.

    :param label: Fixed input kind, independent of the caller's file name.
    :param issues: Analyzer diagnostics in source order.
    :returns: Status 1 for at least one definite error, otherwise 0.
    """
    status = CliResultStatus.SUCCESS
    for issue in issues:
        severity = issue.severity
        # Registered descriptions contain no source fragments, names or literal values.
        if issue.code == LanguageErrorCode.E51_UNKNOWN_SYMBOL:
            severity = "warning"
            reason = "unknown symbol (the host may supply it)"
        elif issue.code == ConfigurationErrorCode.E42_UNRESOLVED_TARGET:
            reason = "unresolved source (only the named file was checked)"
        else:
            reason = get_error_code_path(issue.code)[-1]
        if severity == "error":
            status = CliResultStatus.FAILURE
        location = label
        if issue.span is not None:
            start = issue.span.start
            location = f"{label}:{start.line}:{start.column}"
        print(f"{location}: {severity} {issue.code}: {reason}", file=sys.stderr)
    return int(status)


def run_check(tokens: Sequence[str]) -> int:
    """Read exactly one source without evaluating overrides, imports or logging options.

    :param tokens: Module arguments following ``check_lcl``.
    :returns: Status 0 for help or a clean check, 1 for findings, 2 for invalid input.
    """
    if len(tokens) == 1 and tokens[0] in HELP_OPTIONS:
        print(CHECK_HELP)
        return int(CliResultStatus.SUCCESS)
    if (
        len(tokens) != 2
        or tokens[0] not in ("--expression", "--config")
        or tokens[1].startswith("--")
        or tokens[1] in RESERVED_OPTIONS
        or tokens[0] == "--config"
        and Path(tokens[1]).suffix != ".lclcfg"
    ):
        print(
            f"error {CliErrorCode.E30_USAGE}: expected one source\n\n{CHECK_HELP}", file=sys.stderr
        )
        return int(CliResultStatus.EXCEPTION)
    option, value = tokens
    if option == "--expression":
        return report_issues("expression", analyze_expression(value).diagnostics)
    try:
        source = read_file_source(Path(value), None)
    except LclError as error:
        print(f"config: error {error.code}: cannot read input", file=sys.stderr)
        return int(CliResultStatus.EXCEPTION)
    result = analyze_config(source.text, source_path=source.path)
    return report_issues("config", result.diagnostics)

"""Built-in lclang commands for static inspection and lazy evaluation.

Defines ``parse_lcl_command``, ``eval_lcl_command``, ``builtins_command``.
"""

from lclang.__version__ import __version__
from lclang.cli.builtin_documentation import render_builtin_docs
from lclang.cli.cli_models import CliResult, ParameterDoc
from lclang.cli.command_definition import CommandGroup, cli
from lclang.cli.command_entrance import CliEntrance
from lclang.cli.invocation_context import CliContext
from lclang.error import CliErrorCode, LclCliError
from lclang.error.native_wrap import is_ordinary_failure
from lclang.error.operation_guard import guard_async_failure
from lclang.lang.engine.evaluator.display_capture import capture_runtime_display

# Shared required output binding documented by both built-in commands.
# Unitless parameter names, command groups and entrance objects below define the built-in CLI
# contract. RESULT, EVAL and FORCE preserve exact routing and override spellings; the shared
# immutable entrance keeps module execution consistent with embedded commands.
RESULT_PARAMETER = ParameterDoc(
    "RESULT",
    object,
    True,
    "Use literal text or LCL[...] for an expression. Malformed markers fall back to text.",
)
# Optional evaluated-inspection switch for the parse command.
EVAL_PARAMETER = ParameterDoc(
    "EVAL",
    bool,
    False,
    "Evaluate RESULT and render the tree. A failure tree can still return status 0.",
    False,
)
# Optional strict parsing switch shared by expression-oriented commands.
FORCE_PARAMETER = ParameterDoc(
    "FORCE",
    bool,
    False,
    "Require valid LCL in a marked RESULT. Put --verbose before a valueless -o FORCE.",
    False,
)
# Boolean opt-in preserves the eval command's value-oriented stdout contract.
TREE_PARAMETER = ParameterDoc(
    "TREE", bool, False, "Render the actual runtime dependency tree", False
)


@cli.command(parameter_docs=(RESULT_PARAMETER, EVAL_PARAMETER, FORCE_PARAMETER))
@guard_async_failure(LclCliError, CliErrorCode.E16_CLI_APPLICATION_POLICY_NATIVE_FAILURE)
async def parse_lcl_command(context: CliContext) -> CliResult:
    """Render the dependency tree for RESULT, optionally after evaluation.

    :param context: Current module-command invocation.
    :returns: Successful unevaluated or post-evaluation inspection tree.

    .. note::
       Ordinary RESULT failures are retained in the Frame cache and rendered.
    """
    if await context.frame.get("EVAL") is True:
        with capture_runtime_display() as capture:
            try:
                await context.frame.get("RESULT")
            except Exception as error:
                if not is_ordinary_failure(error):
                    raise
        return CliResult.success("\n".join(capture.to_lines()))
    tree = context.frame.inspect_variable("RESULT")
    return CliResult.success("\n".join(tree.to_lines()))


@cli.command(parameter_docs=(RESULT_PARAMETER, FORCE_PARAMETER, TREE_PARAMETER))
@guard_async_failure(LclCliError, CliErrorCode.E16_CLI_APPLICATION_POLICY_NATIVE_FAILURE)
async def eval_lcl_command(context: CliContext) -> CliResult:
    """Evaluate RESULT and render its string representation.

    :param context: Current module-command invocation.
    :returns: Successful evaluated result.
    :raises Exception: If lazy ``RESULT`` evaluation fails.
    """
    if await context.frame.get("TREE") is True:
        with capture_runtime_display() as capture:
            await context.frame.get("RESULT")
        return CliResult.success("\n".join(capture.to_lines()))
    value = await context.frame.get("RESULT")
    return CliResult.success(str(value))


@cli.command()
@guard_async_failure(LclCliError, CliErrorCode.E16_CLI_APPLICATION_POLICY_NATIVE_FAILURE)
async def builtins_command(context: CliContext) -> CliResult:
    """List canonical LCL builtins and namespace methods.

    :param context: Current module-command invocation.
    :returns: Successful deterministic builtin documentation listing.

    .. note::
       Rendering uses static reviewed metadata and does not evaluate the Frame.
    """
    return CliResult.success(render_builtin_docs())


# These three runtime commands share the Frame-based application entrance.
LCLANG_CLI_GROUP = CommandGroup(
    "lclang",
    "Inspect, evaluate, and document LCL builtins. To check source without evaluation, "
    "run python -m lclang.cli check_lcl --help.",
    (parse_lcl_command, eval_lcl_command, builtins_command),
)
# Public entrance used by the module adapter and in-process callers.
LCLANG_CLI_ENTRANCE = CliEntrance(LCLANG_CLI_GROUP, __version__)

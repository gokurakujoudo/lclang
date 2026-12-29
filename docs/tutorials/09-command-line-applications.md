# Command-line applications

`lclang.cli` is a typed async framework for Python scripts whose parameters may
come from declared defaults, `.lclcfg` files, and command-line overrides. The
handler receives one invocation Frame and returns one process-compatible result.

## What you will learn

- how to declare a typed command and route it through an entrance;
- how config, defaults, and overrides become Frame bindings;
- how to expose expected output and exit status;
- why dry-run behavior remains an explicit handler decision.

## Build one complete command

The root `CommandGroup` describes the application but is not a command-line
segment. A decorated async handler receives exactly one `CliContext`.
Configuration parameter rows are rendered in case-insensitive A-Z order, so
help remains easy to scan even when declarations follow business data flow.

<!-- lclang-doc-exec -->
```python
import asyncio
import io
from contextlib import redirect_stdout

from lclang.cli import (
    CliContext,
    CliEntrance,
    CliResult,
    CommandGroup,
    ParameterDoc,
    cli,
)


@cli.command(
    parameter_docs=[
        ParameterDoc("message", str, True, "Message to display", "Hello")
    ]
)
async def greet_command(context: CliContext) -> CliResult:
    """Display the configured greeting."""
    message = await context.frame.get("message")
    return CliResult.success(
        f"{message} (as of {context.as_of_date.isoformat()})"
    )


root = CommandGroup("root", "Greeting tools", [greet_command])
application = CliEntrance(root, version="1.0.0")
output = io.StringIO()
with redirect_stdout(output):
    status = asyncio.run(
        application.run(
            ["python", "greeting.py", "greet", "--as-of", "20260809"]
        )
    )

assert status == 0
assert output.getvalue() == "Hello (as of 2026-08-09)\n"
```

The declared default supplies `Hello` because no config or override replaces
`message`. Argument parsing converts `20260809` to the invocation date, the
handler combines both values, and `CliResult.success` writes the asserted line
to stdout while mapping to status `0`.

For a real `greeting.py` process, replace the capture and assertions after
`application` with this entry point:

```python
if __name__ == "__main__":
    raise SystemExit(asyncio.run(application.run()))
```

`application.run()` reads the current executable and `sys.argv`; `SystemExit`
passes its returned status to the shell. Tests can pass exact token arrays so
shell quoting never becomes part of the unit under test. The
[settlement case study](15-energy-settlement-workflow.md#build-the-complete-settlement-command)
tests a saved entry point in a subprocess as well.

## Layer configuration, override, and dry-run policy

The next command loads derived text from a temporary config, overrides one
dependency, and asks the handler to describe rather than perform its side
effect.

<!-- lclang-doc-case: message-preview -->

`message.lclcfg`:

<!-- lclang-doc-file: message.lclcfg -->
```lclcfg
prefix: 'Hello'
target: 'world'
message: f"{prefix}, {target}!"
```

Run the following program beside the file:

<!-- lclang-doc-exec -->
```python
import asyncio
import io
from contextlib import redirect_stdout
from pathlib import Path

from lclang.cli import (
    CliContext,
    CliEntrance,
    CliResult,
    CommandGroup,
    ParameterDoc,
    cli,
)


@cli.command(
    parameter_docs=[ParameterDoc("message", str, True, "Message to send")]
)
async def send_command(context: CliContext) -> CliResult:
    """Send or preview one configured message."""
    message = await context.frame.get("message")
    prefix = "would send" if context.dryrun else "sent"
    return CliResult.success(f"{prefix}: {message}")


async def main() -> None:
    directory = str(Path.cwd())
    path = Path(directory) / "message.lclcfg"
    application = CliEntrance(
        CommandGroup("root", "Messaging", [send_command]),
        version="1.0.0",
    )
    output = io.StringIO()
    with redirect_stdout(output):
        status = await application.run(
            [
                "python",
                "message.py",
                "send",
                "--config",
                str(path),
                "--override",
                "message",
                "LCL[prefix + ', team!']",
                "--dryrun",
            ]
        )
    assert status == 0, output.getvalue()
    assert output.getvalue() == "would send: Hello, team!\n", repr(
        output.getvalue()
    )
    print(output.getvalue(), end="")


asyncio.run(main())
```

The program prints:

<!-- lclang-doc-output: stdout -->
```text
would send: Hello, team!
```
<!-- /lclang-doc-case -->

The config first defines `prefix`, `target`, and a derived `message`. The lazy
CLI override replaces the whole `message` definition and reads `prefix` from
the lower config layer, yielding `Hello, team!`. `--dryrun` makes the handler
choose `would send`, and the successful result produces the asserted output and
zero status.

Precedence rises from preset to command defaults, config definitions, CLI
overrides, and reserved runtime values. Here the whole `message` definition is
replaced by a valid `LCL[...]` override; that lazy override can still read
`prefix` from the config layer. Ordinary override values are literal strings,
and a valueless override is Boolean `True`. Because definitions evaluate in
their owning Frame, overriding only `target` would not rewrite the already
config-owned `message` definition's lexical lookup.

Override keys may be qualified, for example
`--override service.port 9443` or
`--override service.port "LCL[base_port + 1]"`. The complete key participates
in the same Frame precedence and scoped validation as configuration and Python
values. A `ParameterDoc` may use that same qualified name, so generated help
and required-value checks describe the exact scoped leaf. `LCL[FRAME_PROXY]`
remains valid low-level syntax for explicitly declaring a prefix, but ordinary
configuration should omit it because qualified leaves infer their prefixes.

`SUCCESS`, `FAILURE`, and `EXCEPTION` map to exit statuses `0`, `1`, and `2`.
Help, version, invalid arguments, logging, and the built-in `builtins`,
`parse_lcl`, and `eval_lcl` commands use the same deterministic routing model.

Try `-o RESULT "LCL[1 +]" -o FORCE` with either built-in expression command.
The command exits with status `2` and underlines the syntax error in
`RESULT=LCL[1 +]`. If you mask the value with `RESULT!`, the diagnostic
shows only `RESULT=*masked*` for that argument.

Only a bare `-o FORCE` turns on this check. It applies only to `RESULT` values
wrapped in `LCL[...]`. If you write your own handler named `eval_lcl` or
`parse_lcl`, it still receives the malformed expression as literal text.

CLI overrides are also available while a configuration loader evaluates a
dynamic `using f"..."` target. The same override is reused in the final Frame,
so it can select a file from the prior source context and remain the runtime
winner.

Logger configuration occupies the `logger` scope. Use `logger.console.*` for
console output and `logger.file.<sink>.*` for named files. The reserved
`logger.file.default.*` template supplies missing leaf fields without creating
a file. Explicit sink values, including False, override the template.

All diagnostic console records go to stderr. Command results remain on stdout
for successful results. The same background writer formats console and file
records using `logger.format`; producer threads do no output I/O.
Log lines default to server local time with a numeric offset. Set
`logger.timezone: "utc"` or pass `-o logger.timezone utc` to use UTC with a `Z`
suffix for both console and files, including verbose execution.

```lclcfg
logger.file.default.enabled: False
logger.file.default.directory: "./logs"
logger.file.app.filename: "app.{pid}.log"
logger.file.audit.enabled: True
logger.file.audit.level: "INFO"
```

This enables audit and disables app. `-o logger.file.default.enabled
"LCL[False]"` preserves the audit exception; use `-o logger.file.audit.enabled
"LCL[False]"` to disable audit too. Console is independent. Configuration is
resolved before the unique process scope opens, and cleanup completes before
the CLI returns. Workflow commands use these same framework parameters without
requiring matching business inputs. See the [logger reference](../reference/logger.md).

Every invocation injects seven reserved values before logger configuration is
evaluated. `__as_of_date__` is the Python `date`, `__dryrun__` and
`__verbose__` are Booleans, `__ymd__` is the as-of date in `YYYYMMDD` form,
`__execution_timestamp__` is the local execution time in `YYYYMMDDHHmmss`
form, `__command__` is the selected leaf command name, and `__cli_params__` is
the immutable `CliParams`. Their public Python key constants avoid repeating
these strings in integrations. Configuration can use the names directly to
choose behavior and deterministic log filenames:

```python
from lclang.cli import (
    RUNTIME_AS_OF_DATE_KEY,
    RUNTIME_CLI_PARAMS_KEY,
    RUNTIME_COMMAND_KEY,
    RUNTIME_DRYRUN_KEY,
    RUNTIME_EXECUTION_TIMESTAMP_KEY,
    RUNTIME_VERBOSE_KEY,
    RUNTIME_YMD_KEY,
)
```

```lclcfg
logger.file.app.filename: f"{__command__}-{__ymd__}-{__execution_timestamp__}.log"
```

For a complete `--config` and `--as-of` example that loads a JSON calendar,
see [Load a JSON calendar from CLI configuration](11-business-day-calendars.md#load-a-json-calendar-from-cli-configuration).

## Check source before running a command

The 1.1.4 release predates `check_lcl`. Run
`python -m lclang.cli check_lcl --help` and look for both `--expression`
and `--config`. If your installation lacks this command, use the
[source checkout](../installation.md#install-from-a-source-checkout)
that contains this chapter.

Use the module's `check_lcl` command when a script needs to decide whether
to continue. Give it the expression as you would write it in a configuration
file, without an override marker.

```console
python -m lclang.cli check_lcl --expression "40 + 2"
python -m lclang.cli check_lcl --expression "1 +"
```

The first check exits with status `0` and prints nothing. The second exits
with status `1`. Its diagnostic on stderr points to line 1, column 4,
where the parser expected another operand. Neither command evaluates the
expression. For example, `1 / 0` passes this check because the error arises
when Python divides the values.

To check a file, run `python -m lclang.cli check_lcl --config jobs.lclcfg`.
The checker reads that file alone and reports names the application might
supply. An unresolved import or an unknown host name leaves the status at
`0` unless the checker also finds an error. Invalid options and unreadable
inputs return `2`. See the [CLI reference](../reference/cli.md#check-an-expression-or-configuration-file)
for the complete output contract.

## Trace parsing and evaluation

Place `--verbose` after a leaf command to follow runtime value lookup, caching,
fallbacks, and evaluation without changing command-result stdout:

```console
python -m lclang.cli eval_lcl --verbose -o RESULT "LCL[40 + 2]"
```

Internal trace lines go to stderr and enabled files. Verbose forces thresholds
to DEBUG without enabling disabled sinks or removing source filters. Preparation
records produced before logger configuration is resolved are not replayed. Values use bounded one-line `(type) value`
representations. Mark a binding name with one trailing `!`, such as
`api_token!: load_token()` in configuration or `-o api_token! value`, to render
that exact name's expressions, values, results, and failures as `*masked*`.
References use `api_token` without the marker. Derived values require their own
marker, and application-authored log messages remain the handler's
responsibility.

Each file segment starts with its permanent absolute path. Execution audit
records contain the banner, raw argv as JSON, and sorted winning configuration;
they are not constrained to four initial records. Normal parsing
preserves exact token order and option spellings. Masked override payloads use
`*masked*`; manually created `CliParams` without raw argv fall back to a
reconstructed sequence.

Execution-config rows are the union of declared command parameters and final
configuration-file definitions. Missing optional parameters and unrelated
runtime defaults are omitted, while configured logger variables remain visible.
Each row shows only the winning binding: canonical LCL source for a definition,
or a bounded typed representation for a direct Python or CLI value. Masked
definitions show only `*masked*`; masked direct values retain their type. This
inspection is lazy, so it neither evaluates expressions nor populates Frame
caches. The default file format is a stable pipe-delimited record containing
timestamp, severity, `thread_name(pid)`, logger,
`qualified_module_name.py:lineno:func_name`, and rendered message.

`--verbose` has no short spelling because `-v/--version` remains the root
version operation. Like other common options, verbose belongs after the selected
command. An override still treats its optional next token literally, including
`--verbose`; place the verbose flag before a valueless override.

For example, `eval_lcl --verbose -o RESULT "LCL[1 +]" -o FORCE` returns
`2` for the malformed expression. Moving `--verbose` after `-o FORCE`
turns it into the value of `FORCE`, so the command can print the literal
`LCL[1 +]` and exit successfully. Likewise, `parse_lcl` with `-o EVAL`
can print a failure tree and return `0` because it rendered the tree.

[Previous: Dependency analysis](08-dependency-analysis.md) | [Next: Workflow status](10-workflow-status.md) | [Return to the series introduction](README.md)

See the [exception guide](../reference/exceptions.md) for failure families,
combined execution and cleanup diagnostics, and examples of handling selected
group members while retaining unhandled failures.

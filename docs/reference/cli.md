# Command-line API

Run `python -m lclang.cli --help` to list the built-in commands. The module's
help and usage errors show the command you can type, including the
`python -m lclang.cli` prefix. Try this command to print `42`.

```console
python -m lclang.cli eval_lcl -o RESULT "LCL[6 * 7]"
```

Embedded commands still use the script's filename. For compatibility with
existing scripts, the module's `--version` output still begins with
`__main__.py`.

## Check an expression or configuration file

Use `check_lcl` in scripts that need an exit status without evaluating LCL.
Pass one expression as source text, or name one UTF-8 `.lclcfg` file.

```console
python -m lclang.cli check_lcl --expression "40 + 2"
python -m lclang.cli check_lcl --config jobs.lclcfg
```

The module reads only the file you name. It accepts a UTF-8 byte order mark.
It checks syntax and type errors that the [static analyzer](analysis.md)
can establish from the source and standard declarations. It never calls a
host function, resolves logger settings, evaluates a source target or reads
an imported file. A name missing from this catalog might come from the host,
so the checker reports it as a warning. Unresolved imports also leave part
of the configuration unchecked. Use `analyze_config` with a type snapshot
and source catalog when you need that information.

| Exit status | Meaning |
| --- | --- |
| `0` | No definite errors. Warnings and information may still appear. |
| `1` | The analyzer found a syntax error or another definite problem. |
| `2` | The arguments are invalid or the selected input cannot be read or decoded. |

Checks leave stdout empty. Diagnostics go to stderr with the input kind,
one-based line and column when available, severity, code and a short
description. They omit source excerpts, values and file paths. Use
`check_lcl --help` to print help on stdout. The module handles this command
before starting a runtime invocation. It accepts no runtime flags or
overrides. Pass the expression itself, without the `LCL[...]` override marker.
If an expression starts with `--` or matches a runtime option such as `-o`,
wrap it in parentheses so the checker can distinguish it from an option.

## Choose a runtime command

| Input | Behavior |
| --- | --- |
| `eval_lcl -o RESULT "40 + 2"` | Print the literal text `40 + 2`. |
| `eval_lcl -o RESULT "LCL[40 + 2]"` | Evaluate the expression and print `42`. Malformed marked text normally falls back to a string. |
| `eval_lcl -o RESULT "LCL[1 +]" -o FORCE` | Reject the malformed marker with status `2`. A valid expression still runs. |
| `parse_lcl -o RESULT "LCL[1 / 0]" -o EVAL` | Evaluate and print the failure tree. Rendering that tree can succeed with status `0`. |

Put `--verbose` before a valueless `-o FORCE`. In `-o FORCE --verbose`,
the override takes `--verbose` as its string value, so strict parsing stays off.

`eval_lcl` writes the value to stdout. `-o TREE` selects the actual runtime tree.
`parse_lcl` renders static inspection, and `-o EVAL` captures the actual runtime
tree including ordinary failures. See [text diagnostics](text-display.md) for
cache leaves, inline error reasons and `logger.traceback_style`.

If a command fails, [look up the `LCL` code](errors.md#find-the-failing-operation)
and follow the source location to the failing expression. When the report
lists several failures, [check which steps completed](exceptions.md#handler-frame-cleanup-and-result-output)
before running the command again.

## Application commands and logging

A console stream supplied through `CliConfig.log_config` is borrowed from the
application. Invocation cleanup does not close that stream, so accepted log
records can drain before the logger scope ends. File or override definitions
still take precedence over framework defaults.

Workflow variable defaults occupy a separate lowest-priority binding environment.
`Command.default_bindings` retains these declarations without evaluating them;
each invocation owns fresh factory caches. Existing entrance, preset, parameter,
configuration, and CLI precedence is unchanged. Help marks defaulted variables
optional, safely renders fixed values (including `None`), and displays factories
as `<factory>`. A dataclass field fallback also makes a workflow input optional
when all of its unresolved uses have a field fallback. These field fallbacks
apply only to their mapping locations and do not create LCL bindings.

`lclang.cli` is a typed async framework for Python scripts whose parameters may
come from declared defaults, `.lclcfg` files, and command-line overrides. A
decorated command handler receives one `CliContext`, including its invocation
Frame, as-of date, dry-run flag, and logging context, and returns a deterministic
`CliResult`.

`CliEntrance(group, lcl_mixin={"service": service})` supplies shared host values
and callables to every command routed through the entrance, including commands
inside nested groups and workflows converted with `to_cli()`. The entrance
copies the mapping shallowly at definition time; the referenced objects remain
shared. Binding names are validated and trailing `!` markers retain masking.

Each invocation combines these defaults with the selected command's host preset
before config expressions and logger settings are evaluated. Precedence is
entrance `lcl_mixin`, command/workflow preset, parameter defaults, config, then
CLI overrides, with later layers winning. Workflow `lcl_mixin` is part of its
command preset and therefore wins over entrance defaults. Host helpers do not
automatically become CLI parameters. Dynamic `using` targets keep the loader's
existing scope and do not receive host presets.

Original command definitions remain unchanged. Invocations own separate Frames
and caches, while supplied objects retain their ordinary shared Python state.
Running a command directly with `command.run()` does not apply entrance bindings.

The CLI resolves logging from the same final Frame as application configuration.
`CliConfig.log_config` supplies a `LoggerHandlerConfig` declaration; `.lclcfg`
settings and `-o` overrides replace the corresponding `logger.*` leaves.
`logger.console` controls the console and `logger.file.<sink>` declares named
files. `logger.file.default` supplies missing fields without creating a sink.
Explicit sink values always win over this template, regardless of which source
supplied the template. Thus a CLI default.enabled=False preserves a configured
sink's explicit enabled=True; override that sink directly to close it.

The logger scope starts after configuration is resolved and remains active
through command execution, workflow resources, and Frame cleanup. Preparation
errors go directly to stderr. Normal output drain completes before returning.
Overlapping CLI entry invocations are rejected because root logging is global.
All diagnostic console records use stderr; successful command results retain
stdout. The shared format uses local time with microseconds and a numeric offset
by default; `-o logger.timezone utc` selects UTC with a `Z` suffix. The timezone
setting also applies under `--verbose`. Verbose records display `TRACE` while
remaining DEBUG records. Their default prefix contains time, pid and thread;
other records retain source name, file/line and function. Explicit formats remain
effective. Each permanent file segment begins
with its absolute path. Execution audit records contain the banner, exact
redacted argv and lazy winning configuration without fixed initial positions.

`--verbose` enables runtime DEBUG diagnostics and lowers global and enabled
sink thresholds to DEBUG, retaining lower existing thresholds. Disabled sinks
stay disabled and source filters remain effective. Preparation records are not
replayed. Value rendering remains bounded and respects trailing-bang masks.
`-v/--version` retains its existing meaning.

Verbose records describe successful evaluations, input sources, cached values
and shared results. A first failure includes a short reason, the actual
execution phase and the request/owner context. Root requests summarize propagation
and committed failure caches once. Cached failures reference the same failure
identifier. The final exception diagnostic
shows that identifier and retains complete source and value snapshots.

Each new evaluation has one completion event; its returned value is not logged
again as another new-evaluation read. Successful roots add one dependency tree.
Dynamic using targets emit one resolution event with the target path, declaration
position and evaluation ID. Group reports share identical call prefixes and keep
member order. Python callables include their implementation location when known.

Once a command starts, its Frames close in reverse order while the invocation
logger is still active. The CLI writes the result after cleanup and then logs
any workflow summary. If cancellation interrupts a close, the CLI waits for
the remaining Frames before propagating the first cancellation. Its cause
retains later interruptions and cleanup failures in order.

Command execution and resource cleanup produce one final exception report on
stderr. File reports retain application and external-library Python stacks and
native causes by default; `-o logger.traceback_style full` includes lclang frames.
The traceback portion uses concise references for LCL exceptions whose full diagnostic was
already shown. A later output failure is reported separately and references an
earlier command failure when present. Successful command output remains stdout.

Logger expressions can use `__as_of_date__`, `__dryrun__`, `__verbose__`,
`__ymd__`, `__execution_timestamp__`, `__command__`, and `__cli_params__`.
The date and command metadata retain the existing runtime-key semantics.
Ordinary CLI values are strings; numeric, Boolean and collection overrides use
`LCL[...]`. No logger-specific coercion is added. Unknown logger keys are errors,
including in Workflow commands where valid logger keys bypass business-input
validation. See the [logger reference](logger.md) for the complete sink contract.

The built-in `parse_lcl` and `eval_lcl` handlers check the syntax of
`-o RESULT "LCL[...]"` when you pass `-o FORCE` without a value. This rule
follows the handler even if you rename the command or nest it in a group.
Application handlers named `parse_lcl` or `eval_lcl` keep the usual fallback
to literal text.

If a parameter declaration, entrance binding, command preset, configuration
file or CLI override masks `RESULT`, the syntax diagnostic shows
`RESULT=*masked*` and omits the source text. A masked parameter declaration
applies even when it has no default. The original syntax error remains
available to Python code as the cause of the usage error.

Invalid marked logger overrides fail when the CLI validates the effective
field.

Dry-run remains an explicit handler decision, so the framework never pretends
to know whether an application-specific side effect is safe.


## Invocation audit

The audit log keeps the order and spelling of parsed arguments. The parser
records where each override value occurs, including earlier values for a
repeated name. The last value wins, but marking any occurrence with `!` masks
every value for that name. Masks from the effective Frame also apply. An
option such as `--verbose` in a value position stays a value.

If you construct `CliParams` by hand, the audit reconstructs the command
from its validated fields unless the raw tokens match those fields one for
one. When the parser can read a repeated override in a manual invocation,
its `!` still protects the final value in the reconstructed command.
The configuration summary shows the winning bindings without evaluating
expressions or formatting masked values.

## Workflow exit summary

For commands from `workflow.to_cli()`, both `Command.run()` and
`CliEntrance.run()` submit a final INFO record after command output and
before the logger stops accepting records. The logger drains it in order
with the other records. Normal formats, filters and thresholds apply.

The summary keeps the workflow root status even if closing command Frames
or writing output changes the command result. For example,
`workflow=settle root_status=SUCCESS exit_code=2` means the workflow succeeded
and the command failed afterward. A later logger shutdown error can still
change the returned code. Use the process exit code for scheduling decisions.

Nested calls, ordinary commands, help, version requests and invocations
without a workflow result emit no summary. Cancellation still propagates.

## Parameter help

Command help groups documented parameters by their full parent scope, with
unqualified names in a first `(global)` block. Scopes and rows sort alphabetically
(ignoring case), and rows retain full names for copying into `-o` overrides.
Type annotations omit the `collections.abc.` prefix, including nested types.

Static defaults make an input optional and appear as `default=...`. Help uses
the same precedence as execution: entrance bindings, command/workflow presets,
then declared parameter defaults. A preset entry containing `None`, `False`,
zero, or an empty container is still a default. `ParameterDoc.default=None`
retains its existing meaning of no declared default. Defaults use bounded,
single-line representations; masked values appear as `*masked*`.

Help never loads the selected `-c` file, evaluates configuration expressions,
initializes logging, or runs the command. Extra host helpers are not parameters.

## Trusted command discovery

`lclang.cli.scan_commands(module, name, description)` imports the developer's
own trusted Python package and submodules in deterministic order. It collects
public module-level Commands, deduplicates re-exports by identity and rejects
distinct commands sharing a name. Importing developer-owned code is the intended
extension mechanism; this API is not a scanner for hostile or untrusted modules.

See the [CLI tutorial](../tutorials/09-command-line-applications.md) for a
progressive application and [workflow reference](workflow.md) for conversion.

See [errors and diagnostic codes](errors.md) for exception fields, specific
codes, cause chains, and executable troubleshooting examples. Ordinary library
validation uses `LclValidationError`; native callback and operation failures
retain their original exception in `__cause__`.

The [exception guide](exceptions.md) describes each failure family, grouped
execution and cleanup failures, actual diagnostic output, and application
handling with `except*` and native control signals.

Native controls, including iterator termination and groups that contain it,
propagate after owned Frames close. Earlier ordinary failures remain in their
cause chain. Logger configuration or startup failures also retain invocation
cleanup failures in a combined diagnostic rather than hiding them during final
cleanup.

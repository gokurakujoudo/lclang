# Case Study: Energy Settlement Workflow

## What you will learn

This chapter builds a complete command for a cold-storage operator. At the end
of each shift, the operator turns two electricity-meter readings into a billable
usage figure, applies the contracted tariff and tax, and writes a settlement
file for the finance team.

Imagine this is the hand-off between the facilities desk and accounting. The
facilities desk owns the readings, the commercial contract owns the rate, and
finance needs a repeatable report plus enough evidence to explain a failure the
next morning. That division of responsibility is why this is a workflow rather
than one large Python function.

The example combines the pieces from the configuration, CLI, logging, masking,
scoped-values, and tree-workflow chapters. It demonstrates how to:

- configure scoped meter, tariff, customer, path, and secret values in `.lclcfg`;
- pass intermediate results between ordered tasks with `TaskVar`;
- acquire the result file as a context resource available to the owning subtree;
- write ordinary step logs followed by the final workflow status tree;
- retain exceptions and failed status in the same log file;
- run sunny, rainy, dry-run, verbose, and help commands; and
- prove that help exposes every external value but no intermediate value.

Documentation tests run this case inside a separate `TemporaryDirectory`, so
its configuration, reports, and logs disappear after verification. To try the
example, save the configuration and `settlement.py` in the same directory, then
run the operator commands shown below. The separate test program exercises both
the application object and the actual process entry point.

## Start with the configuration contract

The settlement policy groups scoped names on consecutive rows and separates
functional sections with blank lines. Qualified leaves infer their prefixes,
so no `FRAME_PROXY` declarations are needed. The writer credential has a
trailing `!`, so lclang-owned diagnostics mask its definition, value, and
failures without changing the runtime name.

<!-- lclang-doc-case: settlement-config -->

`settlement.lclcfg`:

<!-- lclang-doc-file: settlement.lclcfg -->
```lclcfg
# scope: report paths
paths.output_dir: f"{__dir__}/results" # Output directory
paths.output_name: "settlement.txt" # Output filename

# scope: meter readings
meter.start: 1000.0 # Opening cumulative kWh
meter.end: 1250.0 # Closing cumulative kWh

# scope: tariff policy
tariff.unit_rate: 0.18 # USD per kWh
tariff.tax_rate: 0.08 # Tax decimal

# Customer and credential
customer.name: "North Harbor Cold Storage" # Report customer
secrets.account_token!: "warehouse-writer-token" # Writer token

# CLI logging and lunch
logger.file.app.directory: __dir__ # Formal log directory
logger.file.app.filename: "settlement.log" # Formal log filename
logger.file.app.level: "INFO" # Application threshold
lunch.options: ["noodles"] # Successful-run lunch choice
```

Run the following program beside the file:

<!-- lclang-doc-exec -->
```python
import asyncio
from pathlib import Path

from lclang.config import load_config


async def main() -> None:
    directory = str(Path.cwd())
    root = Path(directory)
    config_path = root / "settlement.lclcfg"

    config = await load_config(config_path)
    frame = config.to_frame()
    try:
        assert await frame.get("paths.output_name") == "settlement.txt"
        assert await frame.get("tariff.unit_rate") == 0.18
        assert await frame.get("customer.name") == "North Harbor Cold Storage"
        assert frame.is_masked("secrets.account_token") is True
        assert config.masked_names == frozenset({"secrets.account_token"})
    finally:
        await frame.close()


asyncio.run(main())
```

The program completes without console output. Its assertions check the loaded
configuration and masking metadata.
<!-- /lclang-doc-case -->

The scoped names are still exact names. `tariff.unit_rate` does not use relative
lookup, and a CLI override must use that complete spelling. The log settings are
scoped beneath `logger` and consumed by the CLI framework before it creates the
invocation logger.

## Build the complete settlement command

The full program below has four business tasks:

1. validate the readings and calculate usage;
2. calculate the energy subtotal;
3. calculate tax and the final total; and
4. render the finance report.

The first three tasks explicitly publish their outputs to the shared execution
Frame. The next sibling reads those values through its own derived task Frame.
The report stream is different: it belongs only to the final task and its
descendants, so an async context task opens it, mixes it into that task Frame,
and closes it afterward.

This teaching example uses `float` and `round` to keep the calculation visible.
Production billing needs an explicit decimal precision and rounding policy. The
file context opens the destination in write mode before the report action checks
the credential. A later failure or cancellation can leave an empty or partial
file, and opening an existing file truncates it. Choose a staging and atomic
publication strategy, failure reconciliation, and idempotent retry policy for
the real application. Dry-run avoids the file write because this example
explicitly substitutes `StringIO`.

Notice the keyword form used for every dataclass value, such as
`ReadingArgs(start=meter_start.quote, end=meter_end.quote)`. A reader can see
which workflow variable feeds which Python field without remembering field
order. The same form is used when actions return outputs.

<!-- lclang-doc-case: settlement-workflow -->

`settlement.lclcfg`:

<!-- lclang-doc-file: settlement.lclcfg -->
```lclcfg
# scope: report paths
paths.output_dir: f"{__dir__}/results" # Output directory
paths.output_name: "settlement.txt" # Output filename

# scope: meter readings
meter.start: 1000.0 # Opening cumulative kWh
meter.end: 1250.0 # Closing cumulative kWh

# scope: tariff policy
tariff.unit_rate: 0.18 # USD per kWh
tariff.tax_rate: 0.08 # Tax decimal

# Customer and credential
customer.name: "North Harbor Cold Storage" # Report customer
secrets.account_token!: "warehouse-writer-token" # Writer token

# CLI logging and lunch
logger.file.app.directory: __dir__ # Formal log directory
logger.file.app.filename: "settlement.log" # Formal log filename
logger.file.app.level: "INFO" # Application threshold
lunch.options: ["noodles"] # Successful-run lunch choice
```

Save this application as `settlement.py` beside the configuration:

<!-- lclang-doc-file: settlement.py -->
```python
import asyncio
import io
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from lclang.cli import CliEntrance, CommandGroup
from lclang.workflow import (
    ExecutionStatusManager,
    TaskContext,
    define_context_task,
    define_task,
    define_variable,
    define_workflow,
)


@dataclass
class ReadingArgs:
    start: float
    end: float


@dataclass
class UsageArgs:
    usage: float
    unit_rate: float


@dataclass
class TaxArgs:
    subtotal: float
    tax_rate: float


@dataclass
class FileArgs:
    output_dir: str
    output_name: str


@dataclass
class ReportArgs:
    customer_name: str
    usage: float
    subtotal: float
    tax: float
    total: float
    account_token: str
    stream: TextIO
    output_dir: str
    output_name: str


@dataclass
class NumberOutput:
    value: float


@dataclass
class TaxOutput:
    tax: float
    total: float


@dataclass
class FileOutput:
    stream: TextIO


@dataclass
class ReportOutput:
    path: str


meter_start = define_variable[float](
    "meter.start", "Opening cumulative meter reading in kWh"
)
meter_end = define_variable[float](
    "meter.end", "Closing cumulative meter reading in kWh"
)
unit_rate = define_variable[float](
    "tariff.unit_rate", "Contract energy price in USD per kWh"
)
tax_rate = define_variable[float](
    "tariff.tax_rate", "Settlement tax rate as a decimal"
)
customer_name = define_variable[str](
    "customer.name", "Customer name printed on the settlement"
)
output_dir = define_variable[str](
    "paths.output_dir", "Directory that receives the settlement file"
)
output_name = define_variable[str](
    "paths.output_name", "Settlement output filename"
)
account_token = define_variable[str](
    "secrets.account_token",
    "Writer credential required before report creation",
    is_masked=True,
)

# Intermediate variables are assigned before later tasks read them.
usage = define_variable[float]("usage")
subtotal = define_variable[float]("subtotal")
tax = define_variable[float]("tax")
total = define_variable[float]("total")
report_stream = define_variable[TextIO]("report_stream")


async def calculate_usage(
    context: TaskContext,
    args: ReadingArgs,
    status_mgr: ExecutionStatusManager,
) -> NumberOutput:
    with status_mgr.add_step("subtract_readings", "Validate and subtract readings"):
        if args.end <= args.start:
            raise ValueError(
                f"end reading {args.end} must exceed start reading {args.start}"
            )
        value = args.end - args.start
    context.logger.info("validated usage=%.2f kWh", value)
    return NumberOutput(value=value)


async def calculate_subtotal(
    context: TaskContext,
    args: UsageArgs,
    status_mgr: ExecutionStatusManager,
) -> NumberOutput:
    with status_mgr.add_step("price_usage", "Multiply usage by contracted rate"):
        value = round(args.usage * args.unit_rate, 2)
    context.logger.info("calculated subtotal=%.2f USD", value)
    return NumberOutput(value=value)


async def calculate_tax(
    context: TaskContext,
    args: TaxArgs,
    status_mgr: ExecutionStatusManager,
) -> TaxOutput:
    with status_mgr.add_step("apply_tax", "Apply settlement tax"):
        tax_value = round(args.subtotal * args.tax_rate, 2)
        total_value = round(args.subtotal + tax_value, 2)
    context.logger.info(
        "calculated tax=%.2f USD total=%.2f USD", tax_value, total_value
    )
    return TaxOutput(tax=tax_value, total=total_value)


@asynccontextmanager
async def open_report(
    context: TaskContext,
    args: FileArgs,
    status_mgr: ExecutionStatusManager,
) -> AsyncIterator[FileOutput]:
    path = Path(args.output_dir) / args.output_name
    if context.is_dryrun:
        context.logger.info("DRY RUN would create settlement report %s", path)
        stream: TextIO = io.StringIO()
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("w", encoding="utf-8")
        context.logger.info("opened settlement report %s", path)
    try:
        yield FileOutput(stream=stream)
    finally:
        stream.close()
        context.logger.info(
            "%s settlement report %s",
            "discarded dry-run" if context.is_dryrun else "closed",
            path,
        )


async def write_report(
    context: TaskContext,
    args: ReportArgs,
    status_mgr: ExecutionStatusManager,
) -> ReportOutput:
    with status_mgr.add_step("render_report", "Render the finance settlement"):
        if not args.account_token:
            raise ValueError("writer credential is empty")
        text = (
            "Warehouse energy settlement\n"
            f"Customer: {args.customer_name}\n"
            f"Usage: {args.usage:.2f} kWh\n"
            f"Subtotal: {args.subtotal:.2f} USD\n"
            f"Tax: {args.tax:.2f} USD\n"
            f"Total: {args.total:.2f} USD\n"
        )
        args.stream.write(text)
    path = str(Path(args.output_dir) / args.output_name)
    context.logger.info(
        "%s settlement report for %s",
        "DRY RUN rendered" if context.is_dryrun else "wrote",
        args.customer_name,
    )
    return ReportOutput(path=path)


usage_task = define_task(
    "calculate_usage",
    "Calculate metered usage",
    task_action=calculate_usage,
    args_mapping=ReadingArgs(start=meter_start.quote, end=meter_end.quote),
    outputs_mapping=NumberOutput(value=usage.quote),
)
subtotal_task = define_task(
    "calculate_subtotal",
    "Price energy usage",
    task_action=calculate_subtotal,
    args_mapping=UsageArgs(usage=usage.quote, unit_rate=unit_rate.quote),
    outputs_mapping=NumberOutput(value=subtotal.quote),
)
tax_task = define_task(
    "calculate_tax",
    "Apply settlement tax",
    task_action=calculate_tax,
    args_mapping=TaxArgs(subtotal=subtotal.quote, tax_rate=tax_rate.quote),
    outputs_mapping=TaxOutput(tax=tax.quote, total=total.quote),
)
file_context = define_context_task(
    "open_report",
    "Own the settlement output file",
    open_report,
    FileArgs(output_dir=output_dir.quote, output_name=output_name.quote),
    FileOutput(stream=report_stream.quote),
)
report_task = define_task(
    "write_report",
    "Write finance settlement",
    task_action=write_report,
    args_mapping=ReportArgs(
        customer_name=customer_name.quote,
        usage=usage.quote,
        subtotal=subtotal.quote,
        tax=tax.quote,
        total=total.quote,
        account_token=account_token.quote,
        stream=report_stream.quote,
        output_dir=output_dir.quote,
        output_name=output_name.quote,
    ),
    context_tasks=[file_context],
)
root_task = define_task(
    "settlement",
    "Settle one meter period",
    children=[usage_task, subtotal_task, tax_task, report_task],
)
workflow = define_workflow("Energy settlement workflow", root_task)
command = workflow.to_cli("settle", "Create one audited energy settlement")
application = CliEntrance(
    command_group=CommandGroup(
        name="root",
        description="Cold-storage settlement tools",
        commands=[command],
    ),
    version="1.0.0",
)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(application.run()))
```

Run this verification program beside the same files. It calls the application
directly, then starts `settlement.py` in a separate process to check the exit
status the shell receives. Both processes use UTF-8 for the captured output
so the program can read the workflow tree even when Windows defaults to a
different encoding.

<!-- lclang-doc-exec -->
```python
import asyncio
import io
import os
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from settlement import application


async def invoke(config_path: Path, *options: str) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = await application.run(
            [
                "python",
                "settlement.py",
                "settle",
                "--config",
                str(config_path),
                *options,
            ]
        )
    return status, stdout.getvalue(), stderr.getvalue()


async def main() -> None:
    directory = str(Path.cwd())
    root = Path(directory)
    config_path = root / "settlement.lclcfg"
    result_dir = root / "results"

    # Help lists the eight external variables and hides five intermediates.
    help_stdout = io.StringIO()
    with redirect_stdout(help_stdout):
        help_status = await application.run(
            ["python", "settlement.py", "settle", "--help"]
        )
    help_text = help_stdout.getvalue()
    assert help_status == 0
    assert "Usage: settlement.py settle [options]" in help_text
    assert "meter.start" in help_text and "secrets.account_token" in help_text
    assert "logger.file.<sink>" in help_text
    assert "logger.file.default" in help_text

    # Sunny: config supplies most inputs; one scoped CLI override changes price.
    sunny_status, sunny_stdout, sunny_stderr = await invoke(
        config_path,
        "--override",
        "tariff.unit_rate",
        "LCL[0.20]",
    )
    assert (sunny_status, sunny_stdout) == (0, "")
    assert "validated usage=250.00 kWh" in sunny_stderr
    assert "[SUCCESS] WORKFLOW: Energy settlement workflow" in sunny_stderr
    assert "[SUCCESS] calculate_usage$action" in sunny_stderr
    result_path = result_dir / "settlement.txt"
    assert result_path.read_text(encoding="utf-8") == (
        "Warehouse energy settlement\n"
        "Customer: North Harbor Cold Storage\n"
        "Usage: 250.00 kWh\n"
        "Subtotal: 50.00 USD\n"
        "Tax: 4.00 USD\n"
        "Total: 54.00 USD\n"
    )
    sunny_log = sorted(root.glob("settlement.*.log"))[-1].read_text(encoding="utf-8")
    assert "validated usage=250.00 kWh" in sunny_log
    assert "calculated subtotal=50.00 USD" in sunny_log
    assert "calculated tax=4.00 USD total=54.00 USD" in sunny_log
    assert "[SUCCESS] WORKFLOW: Energy settlement workflow" in sunny_log
    for output in (sunny_stderr, sunny_log):
        assert output.splitlines()[-1].endswith("workflow=settle root_status=SUCCESS exit_code=0")
    assert "lunch option: noodles" in sunny_stderr
    assert "lunch option: noodles" in sunny_log

    # Rainy: an invalid scoped override fails the first task and logs the error.
    rainy_status, rainy_stdout, rainy_stderr = await invoke(
        config_path,
        "--override",
        "meter.end",
        "LCL[900.0]",
        "--override",
        "paths.output_name",
        "rainy.txt",
    )
    assert rainy_status == 2
    assert "[SKIPPED] calculate_subtotal" in rainy_stderr
    assert "[ERROR] calculate_usage$action" in rainy_stderr
    assert "[SKIPPED] calculate_subtotal$action" in rainy_stderr
    assert "Error in running workflow task 'settlement.calculate_usage' [LCL531811:" in rainy_stderr
    assert "ValueError: end reading 900.0" in rainy_stderr
    assert "[ERROR] WORKFLOW: Energy settlement workflow" in rainy_stderr
    assert "lunch option: no lunch!" in rainy_stderr
    assert not (result_dir / "rainy.txt").exists()
    rainy_log = sorted(root.glob("settlement.*.log"))[-1].read_text(encoding="utf-8")
    assert "end reading 900.0 must exceed start reading 1000.0" in rainy_log
    assert "Error in running workflow task 'settlement.calculate_usage' [LCL531811:" in rainy_log
    assert "Workflow task completed: [settlement.calculate_usage] ERROR" in rainy_log
    assert "[ERROR] WORKFLOW: Energy settlement workflow" in rainy_log
    for output in (rainy_stderr, rainy_log):
        assert output.splitlines()[-1].endswith("workflow=settle root_status=ERROR exit_code=2")
    assert "[SKIPPED] calculate_subtotal" in rainy_log
    assert "lunch option: no lunch!" in rainy_log

    # Dry-run follows every calculation but substitutes an in-memory file.
    dry_status, dry_stdout, dry_stderr = await invoke(
        config_path,
        "--override",
        "paths.output_name",
        "preview.txt",
        "--dryrun",
    )
    assert (dry_status, dry_stdout) == (0, "")
    assert "DRY RUN would create settlement report" in dry_stderr
    assert "DRY RUN rendered settlement report" in dry_stderr
    assert not (result_dir / "preview.txt").exists()
    dry_log = sorted(root.glob("settlement.*.log"))[-1].read_text(encoding="utf-8")
    assert "DRY RUN would create settlement report" in dry_log
    assert "DRY RUN rendered settlement report" in dry_log
    assert "discarded dry-run settlement report" in dry_log

    # Verbose adds parser/evaluation traces to stderr and the same log file.
    verbose_status, verbose_stdout, verbose_stderr = await invoke(
        config_path,
        "--verbose",
        "--override",
        "paths.output_name",
        "verbose.txt",
    )
    assert verbose_status == 0
    assert "validated usage=250.00 kWh" in verbose_stderr
    assert (result_dir / "verbose.txt").is_file()
    assert "Parsed expression" not in verbose_stderr
    assert "Evaluated meter.start" in verbose_stderr
    assert "*masked*" in verbose_stderr
    assert "warehouse-writer-token" not in verbose_stderr
    verbose_lines = [line.rsplit(" | ", 1)[-1] for line in verbose_stderr.splitlines()]
    exact_verbose_messages = (
        "Evaluated meter.start",
        "Evaluated meter.end",
        'Read usage from external input in Frame "cli_runtime": (float) 250.0',
        "Evaluated tariff.unit_rate",
        'Read subtotal from external input in Frame "cli_runtime": (float) 45.0',
        "Evaluated tariff.tax_rate",
        "Evaluated secrets.account_token",
    )
    positions = [
        next(index for index, line in enumerate(verbose_lines) if line.startswith(message))
        for message in exact_verbose_messages
    ]
    assert positions == sorted(positions)
    final_log = sorted(root.glob("settlement.*.log"))[-1].read_text(encoding="utf-8")
    assert "[lclang.parse]" not in final_log
    assert "*masked*" in final_log
    assert "warehouse-writer-token" not in final_log

    # The saved application reads real argv and passes its status to the shell.
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    help_process = subprocess.run(
        [sys.executable, "settlement.py", "settle", "--help"],
        env=environment,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert help_process.returncode == 0
    assert "Usage: settlement.py settle [options]" in help_process.stdout
    failed_process = subprocess.run(
        [
            sys.executable, "settlement.py", "settle", "--config", str(config_path),
            "--override", "meter.end", "LCL[900.0]",
            "--override", "paths.output_name", "process-failure.txt",
        ],
        env=environment,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert failed_process.returncode == 2
    assert "ValueError: end reading 900.0" in failed_process.stderr
    assert not (result_dir / "process-failure.txt").exists()


asyncio.run(main())
```

The program completes without console output. Its assertions check the
results and log contents described below.
<!-- /lclang-doc-case -->

The verification program's `invoke` helper passes exact argument tokens to
`CliEntrance`; its subprocess checks exercise the saved entry point with actual
process arguments and exit statuses. Run these commands with `settlement.py`
and `settlement.lclcfg` in the current directory:

```console
python settlement.py settle --help
python settlement.py settle --config settlement.lclcfg --override tariff.unit_rate "LCL[0.20]"
python settlement.py settle --config settlement.lclcfg --override meter.end "LCL[900.0]"
python settlement.py settle --config settlement.lclcfg --override paths.output_name preview.txt --dryrun
python settlement.py settle --config settlement.lclcfg --verbose
```

## Read the sunny log

The default log format adds timestamps; application logs also retain source
locations. Task completion lines include measured `action_ms` durations. The
following excerpts omit those changing values and some status-tree details:

```text
validated usage=250.00 kWh
Workflow task completed: [settlement.calculate_usage] SUCCESS
calculated subtotal=50.00 USD
calculated tax=4.00 USD total=54.00 USD
opened settlement report .../results/settlement.txt
wrote settlement report for North Harbor Cold Storage
closed settlement report .../results/settlement.txt
Workflow completed: [settle] SUCCESS:
[SUCCESS] WORKFLOW: Energy settlement workflow
└─ [SUCCESS] settlement: Settle one meter period
   ...
lunch option: noodles
workflow=settle root_status=SUCCESS exit_code=0
```

Ordinary `INFO` application logs appear on stderr and in the configured file
before the final tree. Each task's `add_step(...)` scope appears under its
`<task ID>$action` status node, which makes the final tree a
useful audit outline without forcing every calculation into the log message
format.

## Read the rainy log

The rainy override makes the closing reading lower than the opening reading.
The first task raises `ValueError`; the CLI process still closes its Frames and
logger, returns exit status `2`, prints the error records to stderr, and appends
the same evidence to the configured file:

```text
Workflow task error: [settlement.calculate_usage] ERROR
Error in running workflow task 'settlement.calculate_usage' [LCL531811: end reading 900.0 must exceed start reading 1000.0]
├─ Context: workflow task settlement.calculate_usage
└─ Cause
   └─ ValueError: end reading 900.0 must exceed start reading 1000.0
Python traceback:
...
ValueError: end reading 900.0 must exceed start reading 1000.0
Workflow task completed: [settlement.calculate_usage] ERROR
Workflow completed: [settle] ERROR:
[ERROR] WORKFLOW: Energy settlement workflow: ...
   └─ [ERROR] settlement: ...
      ├─ [ERROR] calculate_usage: ...
      │  └─ [ERROR] calculate_usage$action: ...
      │     ...
      ├─ [SKIPPED] calculate_subtotal: Price energy usage
      │  └─ [SKIPPED] calculate_subtotal$action: Price energy usage
      ├─ [SKIPPED] calculate_tax: Apply settlement tax
      │  └─ [SKIPPED] calculate_tax$action: Apply settlement tax
      └─ [SKIPPED] write_report: Write finance settlement
         ├─ [SKIPPED] open_report: Own the settlement output file
         └─ [SKIPPED] write_report$action: Write finance settlement
lunch option: no lunch!
workflow=settle root_status=ERROR exit_code=2
```

The last task shows `SKIPPED`. The summary reports `ERROR` because calculating
usage failed. The CLI returns `2` after cleanup.
No rainy result file is created because execution stops before the file context
is entered. A failure after that context opens the destination can leave an empty
or partial file; the example does not implement rollback or atomic publication.

## Understand the CLI log

The entry point resolves `logger.console` and the named `logger.file` sinks
through the final Frame, then opens one process scope. `logger.file.default`
only supplies absent fields; explicit sink settings always win. Command-line
`-o` overrides use the same qualified keys as the configuration file.

Each invocation creates a new permanent file segment. Its first line identifies
that file. The writer records the execution banner, redacted argv, and lazy
winning configuration without a fixed four-record position. Rotation, when
enabled, closes a segment with the permanent path of its successor. Old
segments are never appended to or renamed.

The sunny, rainy, dry-run, and verbose invocations above therefore have separate
segments. Inspecting the newest segment selects the corresponding invocation.
All application logging goes to stderr and the configured files; command-result
stdout remains available for machine-readable results.

## Understand dry-run and verbose behavior

Dry-run changes the workflow's resource action, not logging ownership. Every
task runs its calculation and closes its context, while the report remains in
memory. Its diagnostic records still use the same background writer.

`--verbose` lowers the global and enabled output thresholds to DEBUG. It never
enables a disabled sink or removes a source filter. Runtime evaluation and
lookup records retain bounded, masked value rendering. Preparation before the
scope starts is not replayed. Every Frame closes before the log queue drains,
so normal cleanup diagnostics remain in the invocation segment.

## Why help is part of the contract

Help shows external workflow inputs plus the shared logger configuration
syntax. Logging keys do not become TaskVars and are not rejected as unknown
workflow business overrides. Rendering help does not load configuration,
evaluate Frames, or open log files.

[Previous: Tree workflows](14-tree-workflows.md) | [Next: Python utilities for downstream applications](16-python-utilities.md) | [Return to the series introduction](README.md)

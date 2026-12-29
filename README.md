<img src="https://gokurakujoudo.github.io/lclang/assets/logo.png" width="108" height="108" alt="lclang logo">

# lclang

[![CI](https://github.com/gokurakujoudo/lclang/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/gokurakujoudo/lclang/actions/workflows/ci.yml?query=branch%3Amain)
[![Coverage: 100% required](https://img.shields.io/badge/coverage-100%25%20required-brightgreen)](https://github.com/gokurakujoudo/lclang/actions/workflows/ci.yml?query=branch%3Amain)
[![PyPI](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fpypi.org%2Fpypi%2Flclang%2Fjson&query=%24.info.version&label=pypi&prefix=v&color=blue&cacheSeconds=300)](https://pypi.org/project/lclang/)
[![Python](https://img.shields.io/pypi/pyversions/lclang)](https://pypi.org/project/lclang/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/gokurakujoudo/lclang/blob/main/LICENSE)

**lclang is a typed, async-first configuration language for Python.**
Python supplies the inputs and LCL (Lazy Context Language) defines the rules.
In the order below, requesting the subtotal makes no calls to the shipping
service. Requesting the total twice takes just one quote.

[Documentation](https://gokurakujoudo.github.io/lclang/) ·
[Tutorials by task](https://gokurakujoudo.github.io/lclang/tutorials/index.html#choose-a-route) ·
[API reference](https://gokurakujoudo.github.io/lclang/reference/index.html) ·
[Look up an error](https://gokurakujoudo.github.io/lclang/reference/errors.html)

## Installation

Use **Python 3.14 or newer**. The package has no third-party runtime dependencies.

```console
python -m pip install lclang
```

The order example below works with [release 1.1.4](https://github.com/gokurakujoudo/lclang/tree/1.1.4/docs).
For `analyze_expression()`, `analyze_config()` and `check_lcl`,
[install the matching source revision](https://gokurakujoudo.github.io/lclang/installation.html#check-for-the-analysis-apis).
Both builds can report `1.1.4`.

**Run only trusted configuration.** Expressions can read files and environment
variables and call the Python functions you supply.

For [rules in a file](https://gokurakujoudo.github.io/lclang/tutorials/04-configuration-files.html),
start with `load_config()`. For a [command](https://gokurakujoudo.github.io/lclang/tutorials/09-command-line-applications.html),
start with `lclang.cli`. For rules in Python, run the example below.

## Start in 60 seconds

Save this as `order.py` and run `python order.py`. The assertions check the
amounts, the number of shipping quotes and whether the calculation closed.

<!-- lclang-doc-exec -->
```python
import asyncio

from lclang.lang import define_frame, define_module


ORDER = define_module(
    "order",
    {
        "subtotal": "unit_price * quantity",
        "shipping": "0 if subtotal >= 50 else quote(subtotal)",
        "total": "subtotal + shipping",
        "summary": 'f"{quantity} items: {total:.2f}"',
    },
)


async def main() -> None:
    calls = 0

    def quote(subtotal: int) -> int:
        nonlocal calls
        calls += 1
        assert subtotal < 50
        return 5

    inputs = {"unit_price": 13, "quantity": 3, "quote": quote}
    async with define_frame(ORDER, preset=inputs) as frame:
        assert await frame.get("subtotal") == 39
        assert calls == 0
        assert await frame.get("total") == 44
        assert calls == 1
        assert await frame.get("total") == 44
        assert await frame.get("summary") == "3 items: 44.00"
        assert calls == 1
    assert frame.closed


asyncio.run(main())
```

A successful run prints nothing. Three items at 13 each cost 39. Only the
request for `total` needs shipping. At 39 the order falls below the free
shipping threshold of 50, so `quote` adds 5. The second read and the
formatted summary reuse the saved total of 44. Leaving `async with` closes
the Frame and waits for its work to finish.

## Why lclang

Suppose a customer changes the order after you calculate shipping. Should you
keep the first quote for an audit, or price the cart again? The application
decides which results to keep. See [why the total stays at 44](https://gokurakujoudo.github.io/lclang/tutorials/08-dependency-analysis.html#why-is-the-total-still-44)
to trace the inputs and compare two ways to refresh the price.

For a single expression, give its result a name and use the same workflow.

<!-- lclang-doc-exec -->
```python
import asyncio

from lclang.lang import define_frame, define_module


TOTAL = define_module("total", {"result": "unit_price * quantity"})


async def main() -> None:
    async with define_frame(
        TOTAL,
        preset={"unit_price": 6, "quantity": 4},
    ) as frame:
        assert await frame.get("result") == 24


asyncio.run(main())
```

`asyncio.run()` starts the event loop for a script. In an async application,
await the coroutine in the application's existing loop.

## The Module and Frame model

### Module: what can be calculated?

`define_module()` parses named expressions into an immutable Module.
You can reuse `ORDER` for every customer. It holds the rules for shipping
and pricing, with no customer data or saved quotes.

### Frame: what do those definitions mean now?

A Frame holds one run's inputs, results and resources. `await frame.get(name)`
follows the names that the expression actually reads. Concurrent requests for
the same definition share work in one event loop. Later reads reuse the
result, including an ordinary failure.

Changing an input leaves saved results in place. Use a fresh Frame for a new
order. To keep some results, [recalculate the affected definitions](https://gokurakujoudo.github.io/lclang/tutorials/06-caching-and-recalculation.html)
in dependency order. The [runtime reference](https://gokurakujoudo.github.io/lclang/reference/runtime.html)
covers parent lookup, limits and cleanup.

## Choose the integration for your policy

| Task | Where to start | Who owns the result |
| --- | --- | --- |
| Evaluate named rules | `define_module()` and `define_frame()` | Reuse the Module and close each Frame. |
| Evaluate one expression in an existing Frame | `await frame.evaluate(source)` | You own the uncached result. |
| Read a configuration file | `load_config()` and `config.to_frame()` | Reuse the Config and close each Frame. |
| Repeat a policy with different inputs | `FrameFactory` or `Config.frame_factory()` | You own each new Frame. |
| Run typed steps | `define_workflow()` and `await workflow.execute()` | You own the shared execution Frame. |
| Print a complete expression | `parse_expression()` and `to_source()` | Keep the syntax tree for that revision. |
| Find possible inputs | `analyze_dependencies(parse_expression(text))` | Inspect names without running the expression. |
| Check types | `analyze_expression()` or `analyze_config()` | Reuse the type snapshot for that revision. |
| Inspect unfinished syntax | `parse_expression_tolerant()` or `parse_config_tolerant()` | Reparse finished text for execution. |

Import `analyze_dependencies` from `lclang.lang.runtime`,
`analyze_expression` from `lclang.lang.analysis` and `analyze_config` from
`lclang.config`. The package root has no public API exports.

## Feature tour

### Configuration files with provenance

Save these definitions as `settings.lclcfg` in UTF-8.

<!-- lclang-doc-case: readme-address -->

<!-- lclang-doc-file: settings.lclcfg -->
```lclcfg
__LCL_VERSION__: 1

service: "catalog"
port: 8443
host: f"{service}.{environment}"
address: f"{host}:{port}"
```

Run this script from the directory containing `settings.lclcfg`.

<!-- lclang-doc-exec -->
```python
import asyncio
from pathlib import Path

from lclang.config import load_config


async def address_for(environment: str) -> str:
    config = await load_config(Path("settings.lclcfg"))
    async with config.to_frame(preset={"environment": environment}) as frame:
        result = await frame.get("address")
        assert isinstance(result, str)
        return result


assert asyncio.run(address_for("staging")) == "catalog.staging:8443"
```
<!-- /lclang-doc-case -->

The file names the service and port. Python supplies `staging`, so `host`
becomes `catalog.staging` and `address` appends `:8443`. The Frame closes
before `address_for` returns. To split a file while preserving where each
definition came from, see [configuration composition](https://gokurakujoudo.github.io/lclang/tutorials/17-configuration-composition.html).

### Expression language

```lcl
profile?.display_name ?? "anonymous"
{name=profile.name, active=true}.name
[item * 2 for item in values if item > 0]
f"{service}: {port}"
(left, right=10) -> left + right
try primary() except ServiceError: fallback()
```

See the [language specification](https://gokurakujoudo.github.io/lclang/reference/language.html)
for precedence, closures, immutable records and control expressions.

### Static analysis and editor support

The [editor example](https://gokurakujoudo.github.io/lclang/reference/analysis.html#connect-a-configuration-editor)
shows how to check unfinished calls, offer completions and
[follow a definition across files](https://gokurakujoudo.github.io/lclang/reference/configuration.html#follow-a-definition-across-files)
without executing the configuration.

### Dependency analysis and runtime inspection

`frame.inspect_variable(name)` shows the selected definition, owner, inputs
and cached result without running the expression. `frame.dependency_snapshot(name)`
compares possible dependencies with the names the calculation actually read.
See [errors and inspection](https://gokurakujoudo.github.io/lclang/tutorials/07-errors-and-inspection.html)
for a failed calculation and its source excerpt.

### Async-first evaluation

An expression can call synchronous and asynchronous Python functions.
The [async integration tutorial](https://gokurakujoudo.github.io/lclang/tutorials/05-async-python-integration.html)
shows how the Frame waits for results and closes resources.

### Reviewed standard namespaces

Use [`get_standard_types()`](https://gokurakujoudo.github.io/lclang/reference/utilities.html#standard-type-declarations)
to inspect the builtin functions and namespaces for text, dates, JSON and
collections. Applications can also use [Python utilities](https://gokurakujoudo.github.io/lclang/tutorials/16-python-utilities.html)
independently of the language engine.

### Command-line applications

Check an expression or a single file without evaluating it.

```console
python -m lclang.cli check_lcl --expression "40 + 2"
python -m lclang.cli check_lcl --config settings.lclcfg
```

The first command prints nothing. The second warns about `environment`
on line 5 because Python supplies it when the application runs. Both exit
with status `0` and leave the file unchanged.

The checker returns `0` for a clean check or warnings alone, `1` for
syntax or type errors, and `2` for input or usage errors. It writes
diagnostics to stderr. It reads only the named file, so missing host
declarations and unresolved imports can produce warnings.

`lclang.cli` combines typed async commands, nested groups, configuration and
overrides, structured help, process-scoped queue logging and explicit dry-run policy.
Handlers receive a `CliContext` and return a `CliResult`.
`CliEntrance(..., lcl_mixin={...})` shares host defaults with every routed
command's configuration and workflow tasks.
See the [CLI reference](https://gokurakujoudo.github.io/lclang/reference/cli.html)
and [CLI tutorial](https://gokurakujoudo.github.io/lclang/tutorials/09-command-line-applications.html).

[Application logging](https://gokurakujoudo.github.io/lclang/tutorials/18-application-logging.html)
covers sink configuration, verbose traces and exception formatting.

### Tree workflows and status

A [workflow](https://gokurakujoudo.github.io/lclang/reference/workflow.html)
runs typed actions in a tree. Each action can publish results for later steps
or [call another workflow](https://gokurakujoudo.github.io/lclang/reference/workflow-calls.html).
The [settlement example](https://gokurakujoudo.github.io/lclang/tutorials/15-energy-settlement-workflow.html)
shows how to turn a workflow into a command and inspect its final task status.

### Business-day calendars

[Calendars](https://gokurakujoudo.github.io/lclang/reference/calendar.html)
classify each date as a business day, a holiday or undefined. Combine a
weekday rule with a holiday list to calculate a settlement date.

## When lclang fits

Use lclang when several settings depend on each other and you need to explain
how a particular run produced a value. For fixed data, a JSON or TOML file may
be enough. Keep application actions such as sending an invoice in Python.

## Practical integration rules

1. Reuse Modules and create a Frame per request, command or job.
2. Supply only the inputs and callbacks the rules need.
3. Use `async with` for Frames you own.
4. For optional names, `await frame.get(name, fallback=value)` returns the
   fallback only if the name is absent throughout the Frame hierarchy.
5. Catch `LclError` at the application boundary and retain its diagnostic
   context. If execution and cleanup both fail, [inspect both errors](https://gokurakujoudo.github.io/lclang/reference/exceptions.html#expression-and-finalizer-failure).

## Production characteristics

The stable 1.x package ships type information (`py.typed`). Its pure Python
lexer, parser and interpreter execute LCL without Python `eval` or `exec`.
The [development guide](https://gokurakujoudo.github.io/lclang/development/index.html)
covers strict typing, executable documentation, concurrency tests and the
100% branch coverage requirement.

For upgrades from 1.0.16, follow the [1.1.0 migration steps](https://github.com/gokurakujoudo/lclang/blob/main/CHANGELOG.md#upgrade-from-1016)
for imports, error handling and logging changes.

## Trust and security

lclang provides no sandbox for hostile input. `env` reads the process
environment. `read_text_file` and configured calendar loaders read files.
Host objects and functions keep their Python capabilities, and command
discovery imports trusted Python modules. Review the configuration, the inputs
you expose and the permissions of the process that runs it.

## Requirements and license

Python 3.14 or newer, no third-party runtime dependencies.
[MIT license](https://github.com/gokurakujoudo/lclang/blob/main/LICENSE).

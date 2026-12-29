# lclang documentation

A typed, async-first configuration expression language for Python. Define
relationships once, supply the context, and calculate only what you need.

- [Quick start](quick-start.md) — Install lclang and make your first calculation.
- [Tutorial series](tutorials/README.md) — Learn through complete, executable examples.
- [Language & API reference](reference/README.md) — Look up syntax, APIs, and lifecycle contracts.
- [Development guide](development/README.md) — Work on the library and run its quality checks.

## Start with one expression

Requires Python 3.14 or newer. Pure Python, with no third-party runtime dependencies.
See [installation](installation.md) for environment setup.

```console
python -m pip install lclang
```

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

Python supplies `unit_price` and `quantity`; LCL owns their relationship. The
definition named `result` multiplies 6 by 4 and returns 24. The Frame supplies canonical
builtins and host inputs, caches the requested value, and closes when the
`async with` block ends. `asyncio.run()` starts the loop at a synchronous
application's boundary; async applications await their existing coroutine.

## Define once. Evaluate in context.

A **Module** is an immutable collection of named definitions. A **Frame** combines
those definitions with inputs, lazy cached results, and owned asynchronous work
for one run. Reuse the Module; create and close a Frame for each independent run.

```text
Module + host inputs → Frame → requested result
                         └── cached dependency snapshots
```

Names resolve on demand. Concurrent readers share in-flight work, and later
reads reuse the snapshot. Changing an input does not automatically invalidate
its dependants. The [Modules and Frames tutorial](tutorials/02-modules-and-frames.md)
walks through this model with runnable Python.

## Find your next topic

Static analysis requires a checkout newer than the 1.1.4 release. Both
can report version `1.1.4`. [Check the imports and install the matching revision](installation.md#check-for-the-analysis-apis)
or [read the 1.1.4 documentation](https://github.com/gokurakujoudo/lclang/tree/1.1.4/docs).

- [Reference index](reference/README.md)
- [LCL V1 language specification](reference/language.md), including immutable records
- [Runtime API](reference/runtime.md), including Frame proxy discovery and records
- [Configuration format and API](reference/configuration.md)
- [Host type declarations](reference/host-types.md) for names, functions and enums
- [Static analysis](reference/analysis.md) for diagnostics, completions and navigation
- [Environment, logging, standard, and workflow utilities](reference/utilities.md)
- [Command-line API](reference/cli.md)
- [Tree workflow API](reference/workflow.md)
- [Business-day calendars](reference/calendar.md)
- [Unified process logging](reference/logger.md)
- [Exceptions and grouped failures](reference/exceptions.md)

## Trust and ownership

lclang is a trusted configuration language, not a hostile-code sandbox.
Host objects and callables retain the capabilities your application gives them.
Keep that boundary narrow, and close caller-owned Frames with `async with`.

These pages are built from the tested Markdown in `docs/`. The
[GitHub Wiki](https://github.com/gokurakujoudo/lclang/wiki) remains an alternative
view of the same documentation.

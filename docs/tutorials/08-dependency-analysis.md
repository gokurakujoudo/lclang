# Dependency analysis

lclang can answer two different questions: what an expression *could* read, and
what one evaluation *did* read. Static analysis works from immutable syntax;
dynamic tracing records actual successful and failed Frame lookups.

## What you will learn

- how eager, conditional, and deferred references differ;
- how to build and query a Module dependency graph;
- how runtime snapshots reconcile predictions with observations;
- which analysis level fits review, ordering, impact, or debugging.

## Analyze one expression without running it

Conditional branches remain possible dependencies even though only one branch
runs for a particular input.

<!-- lclang-doc-exec -->
```python
from lclang.lang import parse_expression
from lclang.lang.runtime import analyze_dependencies

node = parse_expression(
    "cached if enabled else compute(input_value)"
)
references = analyze_dependencies(node)
result = [(str(item.name), item.kind.value) for item in references]

assert result == [
    ("enabled", "eager"),
    ("cached", "conditional"),
    ("compute", "conditional"),
    ("input_value", "conditional"),
]
```

The condition must always read `enabled`, making it eager. `cached` belongs
only to the true branch, while both `compute` and its argument belong only to
the false branch. Static analysis consequently marks all three branch-local
occurrences conditional without choosing a branch.

A name inside an arrow-function body is deferred because creating the function
does not run its body. Repeated references remain separate occurrences so their
source spans and reconciliation evidence are not lost.

## Build and query a Module graph

Graph vertices are local definitions. Names not defined by the Module are
reported as external requirements.

<!-- lclang-doc-exec -->
```python
from lclang.lang import define_module
from lclang.lang.runtime import build_dependency_graph, topological_order

module = define_module(
    "invoice",
    {
        "quantity": "2",
        "subtotal": "quantity * unit_price",
        "total": "subtotal * (1 + tax_rate)",
        "label": '() -> f"{total:.2f}"',
    },
)
graph = build_dependency_graph(module)

assert [str(edge.target) for edge in graph.dependencies("subtotal")] == [
    "quantity",
    "unit_price",
]
assert tuple(str(name) for name in graph.external_names) == (
    "unit_price",
    "tax_rate",
)
assert topological_order(graph) == ("quantity", "label", "subtotal", "total")
```

`subtotal` points to local `quantity` and external `unit_price`; `total` adds
the external `tax_rate`. Those are the only names absent from the Module.
Eager ordering can place `label` early because its reference to `total` is
inside a deferred function body, then orders `subtotal` before `total`.

## Reconcile static and runtime evidence

This example evaluates the true branch. The remote dependency remains a
valid static possibility but is classified as inactive for this run.

<!-- lclang-doc-exec -->
```python
import asyncio

from lclang.lang import define_frame, define_module


async def main() -> None:
    calls = 0

    def remote() -> int:
        nonlocal calls
        calls += 1
        return 99

    module = define_module(
        "choice",
        {"result": "cached if enabled else remote()"},
    )
    async with define_frame(
        module,
        preset={"cached": 42, "enabled": True, "remote": remote},
    ) as frame:
        assert await frame.get("result") == 42
        snapshot = frame.dependency_snapshot("result")
        assert [str(edge.target) for edge in snapshot.dynamic_edges] == [
            "enabled",
            "cached",
        ]
        assert [str(edge.target) for edge in snapshot.reconciliation.inactive] == [
            "remote",
        ]
        assert calls == 0


asyncio.run(main())
```

At runtime, `enabled` resolves true, so evaluation reads `cached` and returns
`42`. It never traverses the false branch, leaving the statically predicted
`remote` occurrence inactive. The empty call count independently confirms that
reconciliation did not execute the skipped host function.

Use `build_dependency_graph(frame)` when parent lookup, shadowing, and host
value terminals matter. Graph construction remains non-evaluating. Rebuild a
Frame graph after changing host bindings because it is an immutable snapshot.

## Why is the total still 44?

Three items at 13 cost 39. Shipping adds 5. Then the unit price changes to
20, so the subtotal should reach 60 and qualify for free shipping. Yet the
cart still shows 44. Which names need to change?

Run this example as one script. The list `quotes` records every call to the
carrier, including the subtotal it received.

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
    },
)


async def main() -> None:
    quotes: list[int] = []

    def quote(subtotal: int) -> int:
        quotes.append(subtotal)
        return 5

    inputs = {"unit_price": 13, "quantity": 3, "quote": quote}
    async with define_frame(ORDER, preset=inputs) as frame:
        before = frame.inspect_variable("total")
        assert before.status.value == "NotEvaluated"
        assert frame.dependency_snapshot("shipping").dynamic_edges == ()
        assert quotes == []

        assert await frame.get("total") == 44
        assert quotes == [39]

        frame.mixin({"unit_price": 20})
        assert await frame.get("unit_price") == 20
        assert await frame.get("total") == 44
        assert quotes == [39]

        tree = frame.inspect_variable("total")
        subtotal, shipping = tree.dependencies
        assert tree.current_value == 44
        assert (subtotal.var_name, subtotal.current_value) == ("subtotal", 39)
        assert (shipping.var_name, shipping.current_value) == ("shipping", 5)
        assert subtotal.dependencies[0].current_value == 20
        previous = frame.dependency_snapshot("shipping")
        assert "quote" in [edge.target for edge in previous.dynamic_edges]
        assert quotes == [39]

        assert await frame.recalculate("subtotal") == 60
        assert await frame.get("shipping") == 5
        assert await frame.get("total") == 44
        assert quotes == [39]

        assert await frame.recalculate("shipping") == 0
        assert await frame.get("total") == 44
        current = frame.dependency_snapshot("shipping")
        assert [edge.target for edge in current.dynamic_edges] == ["subtotal"]
        assert "quote" in [edge.target for edge in current.reconciliation.inactive]
        assert quotes == [39]

        assert await frame.recalculate("total") == 60
        assert await frame.get("total") == 60
        assert quotes == [39]

    async with define_frame(ORDER, preset={**inputs, "unit_price": 20}) as fresh:
        assert await fresh.get("total") == 60
        assert await fresh.get("shipping") == 0
        assert quotes == [39]


asyncio.run(main())
```

The [inspection tree](07-errors-and-inspection.md#inspect-before-and-after-evaluation)
shows what the Frame holds now. The input is already 20, yet the saved
subtotal is 39. Those values can coexist because changing an input leaves
each saved result alone. Inspecting the tree never asks the carrier for a
quote. The [dependency snapshot](../reference/runtime.md#dependency-snapshots)
shows that the earlier shipping calculation did call `quote`.

Refresh `subtotal` first. At 60, the old shipping fee of 5 would give a
total of 65 if you refreshed `total` next. Instead, refresh `shipping`
while the total still reads 44. The free branch reads only `subtotal`, so
the call list stays at `[39]`. Now `total` can add 60 and 0.

[Keep the Frame](06-caching-and-recalculation.md#new-frame-or-recalculation)
if other results must stay fixed and you know which names to refresh.
For a new order, start with a fresh Frame. Its first request for `total`
selects free shipping without a second call to the carrier.
The [recalculation tests](../../tests/lang/runtime/frame/test_recalculation.py)
also cover concurrent refreshes, cancellation and definitions owned by a parent.

## Use dependency evidence for refresh decisions

For a chain such as `rate -> subtotal -> total -> label`, an updated `rate`
requires each affected cached definition to be recalculated in dependency
order if the application intentionally retains that Frame. Conditional branches
can introduce another rate or subtotal that the last evaluation did not read.
An observed snapshot describes that run; an inactive edge can become active
when an input changes. Static edges describe names present in the LCL syntax,
including conditional and deferred occurrences, but cannot predict arbitrary
lookups performed inside a host callback. The default `topological_order`
uses eager edges only and is not a complete order for every future branch.

A Frame graph accounts for the selected owner in a parent hierarchy at the time
it is built. Parent-owned definitions and their snapshots belong to that parent.
Recalculating a child-owned definition does not refresh a parent definition or
any dependants. Calling `recalculate` through a child for a selected parent-owned
definition refreshes that owner, so other children borrowing it can observe the
new snapshot. Rebuild the graph when bindings change. If your application cannot establish
all affected definitions and their owners, create a fresh Frame for the next
independent run instead of using these snapshots as an automatic invalidation
plan. For parent-owned state, replace or refresh the relevant parent according
to its own lifecycle as well; a fresh child still borrows its existing parent.

[Previous: Errors and inspection](07-errors-and-inspection.md) | [Next: Command-line applications](09-command-line-applications.md) | [Return to the series introduction](README.md)

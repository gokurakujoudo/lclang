"""Qualified names in static graphs and published Frame snapshots."""

import asyncio
from collections.abc import Iterator

import pytest

from lclang.error import LclNameError
from lclang.lang import Frame, define_module
from lclang.lang.runtime import build_dependency_graph


def test_module_indexes_scoped_names_once_for_all_expressions() -> None:
    """A single pass serves references and constants alike."""
    scans = 0

    class Names(list[str]):
        def __iter__(self) -> Iterator[str]:
            nonlocal scans
            scans += 1
            return super().__iter__()

    module = define_module("scope", {"x": "a.b + a.b", "y": "a.b", "z": "1"})
    graph = build_dependency_graph(module, scoped_names=Names(["a.b"]))
    assert [edge.target for edge in graph.edges] == ["a.b"] * 3
    assert graph.edges[0].span != graph.edges[1].span
    assert scans == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("inherited", [False, True])
async def test_new_scope_is_visible_before_the_first_read(inherited: bool) -> None:
    """The same names resolve whether supplied at construction or through a mixin."""
    module = define_module("child", {"total": "service.port"})
    values: dict[str, object] = {"service.port": 3}
    async with (
        Frame(define_module("parent", {})) as parent,
        Frame(module, parent=parent) as child,
        Frame(module, values=values) as direct,
    ):
        old = child.dependency_snapshot("total")
        (parent if inherited else child).mixin(values)
        assert child.dependency_snapshot("total") == direct.dependency_snapshot("total")
        assert await child.get("total") == await direct.get("total") == 3
        assert child.dependency_snapshot("total") == direct.dependency_snapshot("total")
        observed = child.dependency_snapshot("total")
        assert observed.reconciliation.confirmed == observed.static_edges
        assert not observed.reconciliation.unexpected
        assert old.static_edges[0].target == "service"


@pytest.mark.asyncio
async def test_mixin_does_not_rewrite_a_published_failure() -> None:
    """An explicit retry replaces the failure and its original evidence together."""
    async with Frame(define_module("case", {"total": "service.port"})) as frame:
        with pytest.raises(LclNameError) as first:
            await frame.get("total")
        failed = frame.dependency_snapshot("total")
        frame.mixin({"service.port": 3})
        with pytest.raises(LclNameError) as second:
            await frame.get("total")
        assert second.value is first.value
        assert frame.dependency_snapshot("total") == failed
        assert await frame.recalculate("total") == 3
        assert frame.dependency_snapshot("total").static_edges[0].target == "service.port"
        assert failed.static_edges[0].target == "service"


@pytest.mark.asyncio
async def test_static_view_is_fixed_before_the_first_await() -> None:
    """A binding added while a branch is suspended belongs to the next evaluation."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def enabled() -> bool:
        started.set()
        await release.wait()
        return False

    module = define_module("scope", {"total": "service.port if enabled() else 0"})
    async with Frame(module, values={"enabled": enabled}) as frame:
        first = asyncio.create_task(frame.get("total"))
        await started.wait()
        frame.mixin({"service.port": 5})
        release.set()
        assert await first == 0
        old = frame.dependency_snapshot("total")
        assert old.static_edges[-1].target == "service"
        assert build_dependency_graph(frame).edges[-1].target_name == "service.port"
        assert await frame.recalculate("total") == 0
        assert frame.dependency_snapshot("total").static_edges[-1].target == "service.port"
        assert old.static_edges[-1].target == "service"

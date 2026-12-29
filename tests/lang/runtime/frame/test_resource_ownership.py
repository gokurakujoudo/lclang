"""Verify lifetime and order independently of the current snapshot dictionary."""

import asyncio

import pytest

from lclang.error import LclEvaluationError
from lclang.lang import define_frame, define_module
from lclang.lang.runtime.frame.default_frame_scope import create_default_frame, default_scope
from lclang.utils.default_binding import DefaultBinding
from tests.lang.runtime.frame.lifecycle_support import SyncResource


@pytest.mark.asyncio
async def test_siblings_borrow_parent_values_across_refresh() -> None:
    """Children never close a parent resource, even after it loses its name."""
    events: list[str] = []
    old, new = SyncResource("old", events), SyncResource("new", events)
    resources = iter([old, new])
    module = define_module("parent", {"resource": "make()"})
    alias = define_module("child", {"borrowed": "resource", "again": "borrowed"})
    async with define_frame(module, preset={"make": lambda: next(resources)}) as parent:
        async with parent.derive(alias) as first, parent.derive(alias) as second:
            results = await asyncio.gather(first.get("borrowed"), second.get("again"))
            assert all(result is old for result in results)
            assert await parent.recalculate("resource") is new
            assert await first.get("again") is old
        assert events == []
        assert await parent.get("resource") is new
    assert events == ["new", "old"]


@pytest.mark.asyncio
async def test_direct_host_arguments_are_borrowed_but_new_wrappers_are_owned() -> None:
    """Host and mixin replacement cannot turn an existing loan into an acquisition."""
    events: list[str] = []
    host = SyncResource("host", events)
    local = SyncResource("local", events)
    wrapper = SyncResource("wrapper", events)

    def identity(value: object) -> object:
        return value

    def wrap(value: object) -> SyncResource:
        assert value is host
        return wrapper

    module = define_module(
        "app",
        {"alias": "identity(host)", "result": "wrap(alias)", "mixed": "local"},
    )
    async with define_frame(
        module, preset={"host": host, "identity": identity, "wrap": wrap}
    ) as frame:
        frame.mixin({"local": local})
        assert await frame.get("result") is wrapper
        assert await frame.get("mixed") is local
        frame.mixin({"local": 0})
    assert events == ["wrapper"]
    assert host.calls == local.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("in_child", [False, True])
async def test_rebinding_during_a_call_retains_the_input_owner(in_child: bool) -> None:
    """The old input is still borrowed when an asynchronous identity call finishes."""
    started, release = asyncio.Event(), asyncio.Event()
    events: list[str] = []
    old = SyncResource("old", events)
    new = SyncResource("new", events)

    async def hold(value: object) -> object:
        started.set()
        await release.wait()
        return value

    module = define_module("call", {"alias": "hold(host)"})
    empty = define_module("empty", {})
    async with (
        define_frame(empty if in_child else module, preset={"hold": hold}) as parent,
        parent.derive(module if in_child else empty) as child,
    ):
        parent.mixin({"host": old})
        task = asyncio.create_task(child.get("alias"))
        await started.wait()
        parent.mixin({"host": new})
        release.set()
        assert await task is old
        assert await parent.get("host") is new
    assert events == []


@pytest.mark.asyncio
async def test_fallback_factory_remains_owned_by_its_default_frame() -> None:
    """A consumer cannot close a borrowed factory result by caching an alias."""
    events: list[str] = []
    resource = SyncResource("default", events)
    module = define_module("app", {"alias": "resource", "local": "new()"})
    bindings = {"resource": DefaultBinding(factory=lambda: resource)}
    async with create_default_frame(bindings) as defaults:
        async with define_frame(
            module, preset={"new": lambda: SyncResource("local", events)}
        ) as frame:
            with default_scope(frame, defaults):
                assert await frame.get("alias") is resource
                await frame.get("local")
        assert events == ["local"]
    assert events == ["local", "default"]


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_refresh", [False, True])
async def test_cleanup_uses_first_acquisition_by_identity(fail_refresh: bool) -> None:
    """Aliasing an earlier acquisition cannot move it ahead of a more recent one."""
    events: list[str] = []

    class Resource(SyncResource):
        def __eq__(self, other: object) -> bool:
            return isinstance(other, Resource)

    x, y, x2 = [Resource(name, events) for name in ("x", "y", "x2")]
    items = iter([x, y, x2])

    def make() -> Resource:
        current = next(items)
        if fail_refresh and current is x2:
            raise ValueError("refresh failed")
        return current

    module = define_module("app", {"x": "make()", "y": "make()", "alias": "x"})
    frame = define_frame(module, preset={"make": make})
    async with frame:
        assert await frame.get("x") is x
        assert await frame.get("y") is y
        assert await frame.get("alias") is x
        if fail_refresh:
            with pytest.raises(LclEvaluationError, match="refresh failed"):
                await frame.recalculate("x")
        else:
            assert await frame.recalculate("x") is x2
        assert events == []
        assert await frame.get("alias") is x
    await frame.close()
    assert events == (["y", "x"] if fail_refresh else ["x2", "y", "x"])

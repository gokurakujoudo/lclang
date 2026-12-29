"""Behavioural contracts for qualified Frame values and proxies."""

from dataclasses import dataclass, field
from typing import ClassVar

import pytest

from lclang.error import LclAttributeError, LclEvaluationError, LclNameError, LclValidationError
from lclang.lang import FRAME_PROXY, FrameProxy, define_frame, define_module
from lclang.lang.runtime import VariableInspectionStatus


@dataclass(frozen=True, slots=True)
class Endpoint:
    """Materialized scoped endpoint used by proxy utility tests."""

    host: str
    port: int = 443
    tags: list[str] = field(default_factory=list[str])


@dataclass(frozen=True, slots=True)
class EndpointGroup:
    """Retain a nested scoped proxy while ignoring class-only state."""

    endpoint: object
    label: ClassVar[str] = "group"


@pytest.mark.asyncio
async def test_scoped_definitions_infer_lazy_python_proxies() -> None:
    """Qualified leaves resolve directly and through one caller-bound proxy."""
    calls = 0

    def produce() -> int:
        nonlocal calls
        calls += 1
        return 21

    module = define_module(
        "scoped",
        {"A": FRAME_PROXY, "A.B.x": "produce()", "A.B.y": "A.B.x * 2"},
    )
    async with define_frame(module, preset={"produce": produce}) as frame:
        proxy = await frame.get("A")
        assert isinstance(proxy, FrameProxy)
        assert repr(proxy) == "FrameProxy(A)"
        private_name = "_private"
        with pytest.raises(LclAttributeError, match="_private"):
            getattr(proxy, private_name)
        missing_name = "missing"
        with pytest.raises(LclAttributeError, match="A.missing"):
            getattr(proxy, missing_name)
        assert await proxy.B.y == 42
        assert await frame.get("A.B.x") == 21
        assert calls == 1
        assert frame.has("A.B")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name", ["path", "get", "field_names", "frame", "trace", "as_record", "key"]
)
async def test_proxy_index_selects_fields_even_when_python_attributes_exist(name: str) -> None:
    """Python and LCL indexes select the same leaf without replacing the Python API."""
    module = define_module("fields", {f"q.{name}": "42", "result": f"q['{name}']"})
    async with define_frame(module) as frame:
        proxy = await frame.get("q")
        assert isinstance(proxy, FrameProxy)
        assert proxy.path == ("q",)
        assert await proxy.field_names() == [name]
        assert await proxy.get(name, 0) == 42
        assert await proxy[name] == await frame.get("result") == 42
        edges = frame.dependency_snapshot("result").dynamic_edges
        assert [str(edge.target) for edge in edges] == [f"q.{name}"]


@pytest.mark.asyncio
async def test_nested_proxy_index_preserves_trace_and_absent_child_semantics() -> None:
    """Only absent fields use defaults, even when an attribute has the same name."""
    module = define_module(
        "nested",
        {"q.path.get": "None", "q.path.bad": "1 / 0", "result": "q['path']['get']"},
    )
    async with define_frame(module) as frame:
        proxy = await frame.get("q")
        assert isinstance(proxy, FrameProxy)
        traced = proxy.with_trace(lambda name, span: None)
        child = traced["path"]
        assert isinstance(child, FrameProxy) and child.trace is traced.trace
        assert child.path == ("q", "path")
        assert await child["get"] is await frame.get("result") is None
        assert await child.get("get", 42) is None
        assert await child.get("path", 42) == 42
        assert await child.get("path") is None
        with pytest.raises(LclEvaluationError, match="division by zero"):
            await child.get("bad", 42)
        with pytest.raises(LclAttributeError, match="q.path.field_names") as missing:
            child["field_names"]
        assert missing.value.code == "LCL261392"
        with pytest.raises(LclAttributeError) as private:
            child["__class__"]
        assert private.value.code == "LCL261391"
        with pytest.raises(LclValidationError) as invalid:
            child[1]  # type: ignore[index]
        assert invalid.value.code == "LCL261111"


@pytest.mark.asyncio
async def test_proxy_index_names_and_records_share_scoped_lookup() -> None:
    """Indexed children materialize sorted override-aware dataclass records."""
    parent = define_frame(
        define_module(
            "endpoints",
            {
                "endpoints.green.host": '"green.example"',
                "endpoints.blue.host": '"blue.example"',
                "endpoints.blue.port": "8443",
            },
        )
    )
    child = parent.derive(
        define_module(
            "endpoint-overrides",
            {
                "endpoints.blue.port": "9443",
                "endpoints.canary.host": '"canary.example"',
            },
        )
    )
    try:
        endpoints = await child.get("endpoints")
        assert isinstance(endpoints, FrameProxy)
        assert await endpoints.field_names() == ["blue", "canary", "green"]
        assert isinstance(endpoints["blue"], FrameProxy)
        assert await endpoints["blue"].port == 9443
        assert await child.evaluate('endpoints["blue"].port') == 9443
        records = [
            await endpoints[name].as_record(Endpoint) for name in await endpoints.field_names()
        ]
        assert records == [
            Endpoint("blue.example", 9443),
            Endpoint("canary.example"),
            Endpoint("green.example"),
        ]
        with pytest.raises(LclAttributeError, match="endpoints.missing"):
            endpoints["missing"]
        with pytest.raises(LclValidationError):
            endpoints[1]  # type: ignore[index]
    finally:
        await child.close()
        await parent.close()


@pytest.mark.asyncio
async def test_proxy_record_validation_defaults_and_failures() -> None:
    """Record conversion preserves None/defaults and reports invalid inputs."""
    frame = define_frame(
        define_module(
            "records",
            {
                "complete.host": "None",
                "complete.endpoint.host": "'nested.example'",
                "broken.host": "1 / 0",
                "missing.port": "80",
            },
        )
    )
    try:
        complete = await frame.get("complete")
        assert isinstance(complete, FrameProxy)
        assert await complete.get("absent", "fallback") == "fallback"
        with pytest.raises(LclValidationError):
            await complete.get(1)  # type: ignore[arg-type]
        assert await complete.as_record(Endpoint) == Endpoint(None)  # type: ignore[arg-type]
        assert (await complete.as_record(Endpoint)).tags == []
        group = await complete.as_record(EndpointGroup)
        nested = group.endpoint
        assert isinstance(nested, FrameProxy)
        assert await nested.host == "nested.example"
        with pytest.raises(LclValidationError, match="dataclass"):
            await complete.as_record(dict)
        with pytest.raises(LclEvaluationError, match="host"):
            missing = await frame.get("missing")
            assert isinstance(missing, FrameProxy)
            await missing.as_record(Endpoint)
        with pytest.raises(LclEvaluationError, match="division by zero"):
            broken = await frame.get("broken")
            assert isinstance(broken, FrameProxy)
            await broken.as_record(Endpoint)
    finally:
        await frame.close()


@pytest.mark.asyncio
async def test_scoped_lookup_uses_caller_hierarchy_and_safe_missing() -> None:
    """A child proxy selects child leaves and falls back to parent leaves."""
    parent = define_frame(define_module("parent", {"A.parent": "40", "A.optional": "None"}))
    child = parent.derive(define_module("child", {"A.child": "2"}))
    try:
        assert await child.evaluate("A.parent + A.child") == 42
        assert await child.evaluate("A?.missing ?? A.parent") == 40
        with pytest.raises(LclNameError, match="unknown variable: A.missing"):
            await child.evaluate("A.missing")
        with pytest.raises(LclNameError, match="unknown variable: missing"):
            await child.evaluate("missing?.value ?? 0")
    finally:
        await child.close()
        await parent.close()


def test_scoped_real_prefix_conflicts_are_eager_and_atomic() -> None:
    """Real ancestors conflict while placeholders and exact overrides work."""
    with pytest.raises(LclValidationError, match="conflict"):
        define_module("bad", {"A": "1", "A.x": "2"})
    module = define_module("good", {"A": FRAME_PROXY, "A.x": "1", "A.y": "2"})
    parent = define_frame(module)
    parent.derive(define_module("child", {"A.x": "3"}))
    with pytest.raises(LclValidationError, match="conflict"):
        parent.mixin({"A.x.deep": 4})
    assert "A.x.deep" not in parent.values


@pytest.mark.asyncio
async def test_closed_descendants_do_not_block_atomic_parent_mixins() -> None:
    """Only open descendants participate in prospective hierarchy validation."""
    parent = define_frame()
    child = parent.derive(define_module("child", {"A": "1"}))
    await child.close()
    parent.mixin({"A.x": 2})
    assert await parent.get("A.x") == 2
    await parent.close()


@pytest.mark.asyncio
async def test_scoped_external_awaitable_is_resolved_lazily() -> None:
    """Host leaves retain the ordinary recursive auto-await boundary."""

    async def value() -> int:
        return 42

    async with define_frame(preset={"A.B.x": value()}) as frame:
        assert await frame.evaluate("A.B.x") == 42


@pytest.mark.asyncio
async def test_scoped_dependencies_and_inspection_use_qualified_leaf() -> None:
    """Static, dynamic, and inspection evidence names the terminal binding."""
    module = define_module("evidence", {"A.x": "40", "result": "A.x + 2"})
    async with define_frame(module) as frame:
        before = frame.dependency_snapshot("result")
        assert [str(edge.target) for edge in before.static_edges] == ["A.x"]
        tree = frame.inspect_variable("result")
        assert [str(item.var_name) for item in tree.dependencies] == ["A.x"]
        assert await frame.get("result") == 42
        after = frame.dependency_snapshot("result")
        assert [str(edge.target) for edge in after.dynamic_edges] == ["A.x"]
        proxy = frame.inspect_variable("A")
        assert proxy.status is VariableInspectionStatus.FRAME_PROXY


@pytest.mark.asyncio
async def test_proxy_operations_reject_recalculation_and_snapshots() -> None:
    """Proxy prefixes are not cached definitions with refreshable evidence."""
    async with define_frame(define_module("proxy", {"A": FRAME_PROXY, "A.x": "1"})) as frame:
        with pytest.raises(LclEvaluationError, match="proxy"):
            await frame.recalculate("A")
        with pytest.raises(LclEvaluationError, match="proxy"):
            frame.dependency_snapshot("A")

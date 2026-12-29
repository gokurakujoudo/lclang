"""Behavioural tests mirroring :mod:`lclang.lang.runtime.module_frame_factory`."""

from collections.abc import Iterator, Mapping
from types import MappingProxyType, SimpleNamespace
from typing import Any, cast

import pytest

from lclang.error import LclSyntaxError, LclValidationError
from lclang.lang import (
    FRAME_PROXY,
    LCL_BUILTINS,
    LCL_IMPORTS,
    LCL_ROOT,
    LCL_RUNTIME,
    Frame,
    FrameId,
    LclRecord,
    define_frame,
    define_module,
    to_source,
)


class DefinitionSource(Mapping[str, str]):
    """Record each visit to the original definitions and optionally fail on a read."""

    def __init__(self, values: dict[str, str], failure: Exception | None = None) -> None:
        """Keep the caller's mapping live to expose repeated reads and later edits."""
        self.values_by_name = values
        self.failure = failure
        self.visits: list[str] = []

    def __iter__(self) -> Iterator[str]:
        """Record every traversal of the source keys."""
        self.visits.append("iterate")
        return iter(self.values_by_name)

    def __getitem__(self, key: str) -> str:
        """Record each read before returning a value or raising the configured error."""
        self.visits.append(key)
        if self.failure is not None:
            raise self.failure
        return self.values_by_name[key]

    def __len__(self) -> int:
        """Return the current source size."""
        return len(self.values_by_name)


@pytest.mark.asyncio
async def test_define_module_snapshots_mapping_once_in_source_order() -> None:
    """A read-only view, custom mapping and dictionary produce detached bindings."""
    original = {"z!": "20", "a": "z + 1"}
    source = DefinitionSource(original)
    modules = [
        define_module("app", original),
        define_module("app", MappingProxyType(original)),
        define_module("app", source),
    ]
    original.clear()
    for module in modules:
        assert list(module.definitions) == ["z", "a"]
        assert module.masked_names == {"z"}
        async with define_frame(module) as frame:
            assert await frame.get("a") == 21
    assert source.visits == ["iterate", "z!", "a"]


def test_define_module_preserves_mapping_read_failure() -> None:
    """The construction error identifies the source operation and its native cause."""
    failure = OSError("reading definition")
    with pytest.raises(LclValidationError) as caught:
        define_module("app", DefinitionSource({"a": "1"}, failure))
    assert caught.value.code == "LCL844890" and caught.value.__cause__ is failure
    assert "lclang operation define_module" in caught.value.__notes__


def test_define_module_accepts_declarations_without_widening_frame_presets() -> None:
    """Proxy markers remain valid definitions and presets still require dictionaries."""
    module = define_module("app", MappingProxyType({"q": FRAME_PROXY, "q.a": "1"}))
    assert list(module.definitions) == ["q", "q.a"]
    with pytest.raises(LclValidationError) as invalid:
        define_frame(module, preset=MappingProxyType({"v": 1}))  # type: ignore[arg-type]
    assert invalid.value.code == "LCL844121"


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ([], "LCL844121"),
        (MappingProxyType({1: "1"}), "LCL844111"),
        (MappingProxyType({"x": 1}), "LCL844111"),
        (MappingProxyType({"x": "1", "x!": "2"}), "LCL851231"),
    ],
)
def test_define_module_validates_snapshot_keys_values_and_masks(source: object, code: str) -> None:
    """Snapshot validation keeps the existing input and mask conflict codes."""
    with pytest.raises(LclValidationError) as caught:
        define_module("app", source)  # type: ignore[arg-type]
    assert caught.value.code == code


@pytest.mark.asyncio
async def test_shortcuts_use_the_complete_default_hierarchy() -> None:
    """Sunny: source definitions see reviewed namespaces and safe builtins."""
    expressions = {
        "result": 'json.encode({"size": len(range(4))})',
    }
    module = define_module("app", expressions)
    expressions["result"] = "0"
    frame = define_frame(module)

    assert await frame.get("result") == '{"size":4}'
    assert frame.parent is LCL_IMPORTS
    assert LCL_IMPORTS.parent is LCL_RUNTIME
    assert LCL_RUNTIME.parent is LCL_BUILTINS
    assert LCL_BUILTINS.parent is LCL_ROOT
    assert LCL_ROOT.parent is None
    assert LCL_ROOT.native_values is True
    assert LCL_BUILTINS.native_values is True
    assert LCL_RUNTIME.native_values is False
    assert LCL_IMPORTS.native_values is False
    assert tuple(LCL_ROOT.values) == ("lhs",)
    assert {"iter", "text", "data", "json", "calendars"} <= set(LCL_BUILTINS.values)
    assert to_source(module.definitions["result"]) != expressions["result"]


@pytest.mark.asyncio
async def test_module_definitions_share_record_attributes_with_python() -> None:
    """Composite record definitions support dependent LCL and Python reads."""
    module = define_module(
        "profile",
        {
            "profile": "{name=first_name, active=enabled}",
            "label": 'f"{profile.name}:{profile.active}"',
        },
    )
    async with define_frame(
        module,
        preset={"first_name": "Ada", "enabled": True},
    ) as frame:
        profile = await frame.get("profile")
        assert isinstance(profile, LclRecord)
        assert profile.name == "Ada"
        assert await frame.get("label") == "Ada:True"


def test_builtin_layer_has_a_fixed_reviewed_inventory() -> None:
    """The standard layer exposes only reviewed utilities and pure operations."""
    expected = {
        "SnowflakeGenerator",
        "abs",
        "all",
        "any",
        "bin",
        "bool",
        "bytes",
        "chr",
        "dict",
        "divmod",
        "enumerate",
        "env",
        "filter",
        "float",
        "format",
        "frozenset",
        "hex",
        "int",
        "isinstance",
        "len",
        "list",
        "map",
        "max",
        "min",
        "oct",
        "ord",
        "pow",
        "parse_ymd",
        "range",
        "read_text_file",
        "recursive",
        "repr",
        "reversed",
        "round",
        "set",
        "slice",
        "sorted",
        "str",
        "sum",
        "tuple",
        "to_ymd",
        "iter",
        "text",
        "data",
        "json",
        "calendars",
        "use_calendar_manager",
        "use_file_system_hardcoded_calendar_loader",
        "zip",
    }
    assert set(LCL_BUILTINS.values) == expected
    assert {"open", "input", "eval", "exec", "compile", "__import__"}.isdisjoint(
        LCL_BUILTINS.values
    )


@pytest.mark.asyncio
async def test_custom_runtime_preset_and_user_module_follow_precedence() -> None:
    """Composite: user, imports, runtime, builtins, and root compose in order."""
    runtime = Frame(
        define_module("runtime", {}),
        FrameId("run:1"),
        values={"cli": SimpleNamespace(scale=3), "shared": 4},
        parent=LCL_BUILTINS,
    )
    module = define_module(
        "app",
        {
            "shared": "7",
            "result": ('json.encode({"value": shared + imported + cli.scale + len([0])})'),
        },
    )
    preset: dict[str, object] = {"shared": 5, "imported": 2}
    frame = define_frame(module, base=runtime, preset=preset)
    preset["imported"] = 100

    assert await frame.get("result") == '{"value":13}'
    assert frame.parent is not None
    assert frame.parent.values == {"shared": 5, "imported": 2}
    assert frame.parent.parent is runtime
    assert runtime.parent is LCL_BUILTINS


@pytest.mark.asyncio
async def test_empty_module_and_custom_preset_still_make_a_user_frame() -> None:
    """An omitted module retains a usable leaf above a detached import layer."""
    frame = define_frame(preset={"answer": 42})
    assert await frame.get("answer") == 42
    assert frame.module.definitions == {}
    assert frame.parent is not LCL_IMPORTS


@pytest.mark.parametrize(
    ("name", "expressions", "error"),
    [
        (1, {}, LclValidationError),
        ("app", [], LclValidationError),
        ("app", {1: "1"}, LclValidationError),
        ("app", {"value": 1}, LclValidationError),
        ("", {}, LclValidationError),
    ],
)
def test_define_module_rejects_invalid_inputs(
    name: object,
    expressions: object,
    error: type[Exception],
) -> None:
    """Rainy: shortcut validation fails before publishing a Module."""
    with pytest.raises(error):
        define_module(name, expressions)  # type: ignore[arg-type]


def test_define_module_preserves_structured_syntax_errors() -> None:
    """Malformed expression source keeps the parser's public error boundary."""
    with pytest.raises(LclSyntaxError):
        define_module("app", {"broken": "1 +"})


@pytest.mark.parametrize(
    ("module", "base", "preset"),
    [
        (object(), LCL_RUNTIME, None),
        (None, object(), None),
        (None, LCL_RUNTIME, []),
        (None, LCL_RUNTIME, {"": 1}),
    ],
)
def test_define_frame_rejects_invalid_inputs(
    module: object,
    base: object,
    preset: object,
) -> None:
    """Rainy: invalid hierarchy inputs cannot yield partial Frames."""
    expected = LclValidationError
    with pytest.raises(expected):
        define_frame(
            cast(Any, module),
            base=cast(Any, base),
            preset=cast(Any, preset),
        )

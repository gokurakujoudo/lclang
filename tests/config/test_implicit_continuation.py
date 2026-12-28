"""Behavioral tests for multiline expressions in configuration definitions."""

from pathlib import Path

import pytest

from lclang.config import ConfigDefinition, load_config, parse_config
from lclang.lang import to_source
from lclang.lang.ast import LclConstant, LclList
from lclang.lang.common.source_location import SourcePosition
from lclang.lang.runtime import DependencyKind, analyze_dependencies
from tests.config.support import MappingResolver


@pytest.mark.asyncio
async def test_continuation_styles_preserve_order_dependencies_and_values() -> None:
    """Each definition chooses its own style and resolves the same forward references."""
    path = Path("pricing.lclcfg")
    text = (
        "single: base + units * price\n"
        "implicit: base + # add the goods\n"
        "    units *\n"
        "    price\n"
        "explicit: base + \\ # add the goods\n"
        "    units * \\\n"
        "    price\n"
        "base: 2\nunits: 8\nprice: 5\n"
    )
    config = await load_config(path, resolver=MappingResolver({path: text}))
    names = ("single", "implicit", "explicit")
    assert tuple(config.definitions) == (*names, "base", "units", "price")
    async with config.to_frame() as frame:
        for name in names:
            refs = analyze_dependencies(config.definitions[name].expression)
            assert [(str(ref.name), ref.kind) for ref in refs] == [
                ("base", DependencyKind.EAGER),
                ("units", DependencyKind.EAGER),
                ("price", DependencyKind.EAGER),
            ]
            assert await frame.get(name) == 42


@pytest.mark.asyncio
async def test_nested_displays_calls_and_operator_breaks_compose() -> None:
    """Bracketed dictionary keys stay inside the display as the outer sum continues."""
    path = Path("nested.lclcfg")
    text = (
        'key: "fee"\n'
        "fees: {\n"
        "    key: [\n"
        "        4,\n"
        "        6\n"
        "    ]\n"
        "}\n"
        "charge: (qty, rate) ->\n"
        "    qty * rate\n"
        "total: charge(\n"
        "    2,\n"
        "    15\n"
        ") +\n"
        "    (fees[key][0]\n"
        "     + fees[key][1])\n"
        "legacy: [ \\\n"
        "    total \\\n"
        "]"
    )
    config = await load_config(path, resolver=MappingResolver({path: text}))
    assert tuple(config.definitions) == ("key", "fees", "charge", "total", "legacy")
    async with config.to_frame() as frame:
        assert await frame.get("total") == 40
        assert await frame.get("legacy") == [40]


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_comments_literals_and_physical_positions(newline: str) -> None:
    """Ignore punctuation in text and comments without shifting the next token."""
    text = newline.join(
        (
            "service.labels!: [ # ]",
            '    "#]", # close )',
            '    f"{port}#("',
            "] # + [ \\",
            'title: "quoted \\"#(+"',
            "port: 80",
        )
    )
    labels, title, port = parse_config(text).declarations
    assert isinstance(labels, ConfigDefinition) and labels.masked
    assert isinstance(labels.expression, LclList)
    first, second = labels.expression.elements
    assert isinstance(first, LclConstant) and first.value == "#]"
    assert second.span.start == SourcePosition(3, 5, text.index('f"'))
    assert labels.span.end == title.span.start == SourcePosition(5, 1, text.index("title:"))
    assert port.span.start == SourcePosition(6, 1, text.index("port:"))
    assert second.span.snapshot is not None and second.span.snapshot.text == text


@pytest.mark.parametrize(
    "operator",
    ["+", "-", "*", "**", "/", "//", "%", "@"]
    + ["<<", ">>", "&", "^", "|"]
    + ["<", "<=", ">", ">=", "==", "!="],
)
def test_binary_operator_breaks(operator: str) -> None:
    """A complete operator at the end of a line binds the next operand."""
    (item,) = parse_config(f"value: left {operator}\nright").declarations
    assert isinstance(item, ConfigDefinition)
    assert to_source(item.expression) == f"left {operator} right"


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("config?.\nserver.\nhost ??\nfallback", "config?.server.host ?? fallback"),
        ("100 if\nready else\n0", "100 if ready else 0"),
        (
            "value is\nnot\nNone and\nnot\nblocked or\nbackup",
            "value is not None and not blocked or backup",
        ),
        ("item not\nin\ndeny and\nitem in\nallow", "item not in deny and item in allow"),
        ("~\nbits", "~bits"),
        ("x ->\ntry: x except: 0", "(x) -> try: x except: 0"),
        ("price +\nusing +\nimport + 1", "price + using + import + 1"),
    ],
)
def test_keyword_and_prefix_breaks(expression: str, expected: str) -> None:
    """Recognize compound operators and distinguish expressions from declarations."""
    (item,) = parse_config(f"value: {expression}").declarations
    assert isinstance(item, ConfigDefinition)
    assert to_source(item.expression) == expected

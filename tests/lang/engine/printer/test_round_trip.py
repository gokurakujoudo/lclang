"""Check meaning at grammar boundaries where punctuation can change a lookup."""

from contextlib import nullcontext
from math import inf

import pytest

from lclang.lang import parse_expression, to_source
from lclang.lang.ast.operator_nodes import BinaryOperator
from lclang.lang.engine.evaluator.ast_interpreter import interpret_expression
from lclang.lang.runtime import analyze_dependencies
from tests.support.property_strategies import ast_shape


@pytest.mark.parametrize("outer", tuple(BinaryOperator))
@pytest.mark.parametrize("inner", tuple(BinaryOperator))
def test_binary_grouping_in_each_operand(outer: BinaryOperator, inner: BinaryOperator) -> None:
    """Every pair must preserve either explicit grouping, including equal ranks."""
    for text in (f"(a {inner} b) {outer} c", f"a {outer} (b {inner} c)"):
        original = parse_expression(text)
        printed = to_source(original)
        assert ast_shape(parse_expression(printed)) == ast_shape(original), text


@pytest.mark.parametrize(
    ("text", "canonical"),
    [
        ("(-a) ** b", "(-a) ** b"),
        ("-(a ** b)", "-a ** b"),
        ("a ** (-b)", "a ** -b"),
        ("a ** (b ** c)", "a ** b ** c"),
        ("(a ** b) ** c", "(a ** b) ** c"),
    ],
)
def test_signs_and_powers(text: str, canonical: str) -> None:
    """A sign to the left of a power binds differently from one on its right."""
    assert to_source(parse_expression(text)) == canonical
    assert ast_shape(parse_expression(canonical)) == ast_shape(parse_expression(text))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("d[()]", "empty"),
        ("d[(1,)]", "singleton"),
        ("d[1,]", "singleton"),
        ("d[1]", "scalar"),
        ("d[(*keys,)]", "singleton"),
        ("d[(1, *keys)]", "pair"),
        ("xs[(0 if flag else 1):3:2]", [1, 3]),
        ("(1).real", 1),
        ("(1)?.real", 1),
        ("(1.5).real", 1.5),
        ("(1e999).real", inf),
        ("-1e999", -inf),
        ('f"{ {1 + 2} }"', "{3}"),
        ('f"{ {1 + 2}=}"', "{1 + 2}={3}"),
        ('f"{ {1: {1 + 2}} }"', "{1: {3}}"),
        ('f"{ {a=3}.a!r}"', "3"),
        ('f"{ {x for x in keys}!s}"', "{1}"),
        ('f"{3:{ {width=2}.width}}"', " 3"),
        ('f"{(try: 1 except: 2)}"', "1"),
        ("((x=(1 if flag else 2)) -> x)()", 1),
        ("((f=(x -> x + 2)) -> f(3))()", 5),
        ("[x for x in (xs if flag else keys) if (x > 1 if flag else False)]", [2, 3]),
        ("try: 1 except (E if flag else F): 2", 1),
        ("with (ctx if flag else other) as c: c", 4),
        ("try: (try: 1 except: 2) except: 3", 1),
        ("try: 1 except E: (try: 2 except: 3) finally: 4", 1),
        ("(flag and 2) and 3", 3),
    ],
)
async def test_printing_preserves_expression_structure_dependencies_and_value(
    source: str, expected: object
) -> None:
    """Run both spellings under bindings that expose ambiguous canonical output."""
    bindings: dict[str, object] = {
        "d": {(): "empty", (1,): "singleton", (1, 1): "pair", 1: "scalar"},
        "keys": [1],
        "xs": [1, 2, 3],
        "flag": True,
        "inf": 42,
        "ctx": nullcontext(4),
    }
    original = parse_expression(source)
    assert await interpret_expression(original, bindings) == expected
    printed = to_source(original)
    restored = parse_expression(printed)
    assert await interpret_expression(restored, bindings) == expected
    assert [(ref.name, ref.kind) for ref in analyze_dependencies(restored)] == [
        (ref.name, ref.kind) for ref in analyze_dependencies(original)
    ]
    assert ast_shape(restored) == ast_shape(original)
    assert to_source(restored) == printed

"""Deterministic AST round-trip properties and bounded parser fuzzing."""

from __future__ import annotations

import asyncio

from hypothesis import given, settings
from hypothesis import strategies as st

from lclang.error import LclSyntaxError
from lclang.lang import Frame, define_module, parse_expression, to_source
from lclang.lang.ast import LclAstNode
from lclang.lang.engine.evaluator.ast_interpreter import interpret_expression
from tests.support.property_strategies import AST_VALUES, ast_shape


@given(
    st.sampled_from(
        (
            "observe(x) if flag else observe(-x)",
            "data[(observe(x),)]",
            "[observe(y) for y in [x, -x] if (flag if y else True)]",
            'f"{ {observe(x)} }"',
            "((n=(observe(x) if flag else 0)) -> n + n)()",
        )
    ),
    st.integers(-20, 20),
    st.booleans(),
)
def test_public_frame_preserves_callback_order_after_printing(
    source: str, x: int, flag: bool
) -> None:
    """A second spelling must choose the same branches and evaluate each input once."""
    calls: list[int] = []

    def observe(value: int) -> int:
        calls.append(value)
        return value

    async def compare() -> None:
        printed = to_source(parse_expression(source))
        module = define_module("pair", {"original": source, "printed": printed})
        values: dict[str, object] = {"observe": observe, "flag": flag, "x": x, "data": {(x,): x}}
        async with Frame(module, values=values) as frame:
            result = await frame.get("original")
            original_calls = calls.copy()
            calls.clear()
            assert await frame.get("printed") == result
            assert calls == original_calls
            assert await frame.get("printed") == result
            assert calls == original_calls

    asyncio.run(compare())


@given(AST_VALUES)
def test_generated_ast_round_trip_preserves_shape_value_and_canonical_source(
    node: LclAstNode,
) -> None:
    """Generated safe ASTs remain structurally and semantically canonical."""
    source = to_source(node)
    parsed = parse_expression(source)
    assert ast_shape(parsed) == ast_shape(node)
    assert to_source(parsed) == source
    assert asyncio.run(interpret_expression(parsed)) == asyncio.run(interpret_expression(node))
    for descendant in parsed.walk():
        assert 0 <= descendant.span.start.offset <= descendant.span.end.offset <= len(source)


@settings(max_examples=500)
@given(st.text(max_size=128))
def test_bounded_unicode_input_returns_ast_or_structured_syntax_error(source: str) -> None:
    """Arbitrary bounded text never leaks parser implementation failures."""
    try:
        expression = parse_expression(source)
    except LclSyntaxError:
        return
    canonical = to_source(expression)
    assert to_source(parse_expression(canonical)) == canonical


def test_recorded_delimiter_operator_and_unicode_regressions() -> None:
    """Explicit rainy fragments remain structured after fuzz minimization."""
    fragments = (
        "(",
        "[1,",
        "{**}",
        "1 +",
        "f'{value'",
        "²",
        "\ud800",
        "\x00",
        "not in",
    )
    for source in fragments:
        try:
            parse_expression(source)
        except LclSyntaxError:
            continue
        raise AssertionError(f"malformed source parsed unexpectedly: {source!r}")

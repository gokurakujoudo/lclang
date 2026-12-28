"""Distinguish overloaded parameters from unions of independent callable values."""

from collections.abc import Callable
from typing import Literal, overload

import pytest

from lclang.lang.analysis import analyze_expression
from lclang.lang.analysis.inference_state import describe_type
from lclang.lang.types import TypeEnvironment, TypeSnapshot


@overload
def by_flag(flag: Literal["A"]) -> int: ...


@overload
def by_flag(flag: Literal["B"]) -> str: ...


def by_flag(flag: str) -> int | str:
    """Describe alternatives without providing an executable implementation."""
    raise AssertionError


def pairs(value: None | list[tuple[int, str]]) -> int:
    """Accept only pairs with both required items."""
    raise AssertionError


@pytest.fixture(scope="module")
def host_types() -> TypeSnapshot:
    """Provide callable variables that have no runtime object."""
    types = TypeEnvironment()
    types.define_function("by_flag", by_flag)
    types.define_function("pairs", pairs)
    types.define_variable("flag", Literal["A", "B"])
    types.define_variable("cb", Callable[[str], int] | Callable[[int], str])
    types.define_variable("nullable", Callable[[int], str] | None)
    types.define_variable("either", Callable[[int], str] | Callable[[int], int])
    types.define_variable("single", Callable[[int], int])
    return types.freeze()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("by_flag(flag)", "int | str"),
        ("either(1)", "str | int"),
        ("single(*b'a')", "int"),
        ("pairs([(1,'ok')])", "int"),
    ],
)
def test_valid_alternatives(text: str, expected: str, host_types: TypeSnapshot) -> None:
    """Preserve all possible results when every branch has a valid call."""
    result = analyze_expression(text, environment=host_types)
    assert not result.diagnostics
    assert describe_type(result.expression_types[0].type) == expected


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("cb(1)", "LCL152191"),
        ("nullable(1)", "LCL152161"),
        ("pairs([()])", "LCL152191"),
        ("pairs([(1,'ok'),()])", "LCL152191"),
        ("single(*'abc')", "LCL152442"),
        ("single(*'a')", "LCL152191"),
    ],
)
def test_incompatible_alternatives(text: str, code: str, host_types: TypeSnapshot) -> None:
    """Preserve the failing branch, even when a different one accepts the call."""
    result = analyze_expression(text, environment=host_types)
    assert result.diagnostics and result.diagnostics[0].code == code
    assert result.expression_types[0].type.kind == "unknown"
    if text.startswith("pairs"):
        span = result.diagnostics[0].span
        assert span and text[span.start.offset : span.end.offset] == "()"

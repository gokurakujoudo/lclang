"""Regression cases for narrowed alternatives and invalid builtin subscripts."""

from datetime import date
from typing import Literal

import pytest

from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeEnvironment


def test_coalesce_filters_null_inside_an_explicit_literal_descriptor() -> None:
    """Keep non-null literal choices and replace only the null alternative."""
    host = TypeEnvironment()
    host.define_variable("nullable", Literal[None])
    host.define_variable("choice", Literal["ok", None])
    host.define_variable("label", Literal["ok"])
    result = analyze_expression(
        "(nullable ?? 3, choice ?? 4, label ?? 5)", environment=host.freeze()
    )
    assert not result.diagnostics
    first, second, third = result.expression_types[0].type.args
    assert first.name == "int"
    assert second.kind == "union" and second.args[0].literals == ("ok",)
    assert second.args[1].name == "int" and third.literals == ("ok",)


@pytest.mark.parametrize(
    "text",
    ["{'x': 1}[[]]", "flags[123]", "[1][today]", "names[imaginary]", "today[0]"],
)
def test_incompatible_builtin_keys(text: str) -> None:
    """Known index errors remain visible even for unevaluated host inputs."""
    host = TypeEnvironment()
    host.define_variable("flags", dict[str, bool])
    host.define_variable("names", list[str])
    host.define_variable("today", date)
    host.define_variable("imaginary", complex)
    result = analyze_expression(text, environment=host.freeze())
    assert result.expression_types[0].type.kind == "unknown"
    (issue,) = result.diagnostics
    assert issue.code == "LCL153192"


def test_uncertain_dictionary_keys_and_numeric_equivalence() -> None:
    """An unknown key cannot prove a mismatch. Equal numeric keys share a lookup."""
    host = TypeEnvironment()
    host.define_variable("key", object)
    host.define_variable("data", bytearray)
    result = analyze_expression(
        "({'name': True}[key], {1.0: 'x'}[1], data[0], [x for x in data])",
        environment=host.freeze(),
    )
    assert not result.diagnostics
    assert [t.name for t in result.expression_types[0].type.args] == ["bool", "str", "int", "list"]
    assert result.expression_types[0].type.args[-1].args[0].name == "int"

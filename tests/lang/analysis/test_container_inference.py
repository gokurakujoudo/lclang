"""Check container element, unpacking and subscription types on real expressions."""

import pytest

from lclang.lang.analysis import analyze_expression
from lclang.lang.analysis.inference_state import describe_type
from lclang.lang.types import TypeEnvironment


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[0, 1, 2]", "list[int]"),
        ('["London", "Tokyo"]', "list[str]"),
        ('{"enabled": True, "active": False}', "dict[str, bool]"),
        ('[1, "A"]', "list[int | str]"),
        ("[]", "list[Unknown]"),
        ("{}", "dict[Unknown, Unknown]"),
        ("()", "tuple"),
        ("(1, True, 1.0)", "tuple[int, bool, float]"),
        ("[1, *[2.5], *(3, True)]", "list[int | float | bool]"),
        ("(1, *[2], None)", "tuple[int | None, Ellipsis]"),
        ("(*[1],)[0]", "int"),
        ("{1, 2.0}", "set[int | float]"),
        ("{'x': True, **{0: 'a'}}", "dict[str | int, bool | str]"),
        ("[1, 2][0]", "int"),
        ("{'x': True}['x']", "bool"),
        ("('a', 1)[-1]", "int"),
        ("('a', 1)[+0]", "str"),
        ("('a', 1)[9]", "Unknown"),
        ("('a', 1)[1 + 0]", "str | int"),
        ("('a', 1)[1:]", "tuple[str | int, Ellipsis]"),
        ("[1, 2][::2]", "list[int]"),
        ("'abc'[1]", "str"),
        ("b'abc'[0]", "int"),
        ("{x=1, y='str'}.x", "int"),
        ("{x=1, y='str'}.y", "str"),
        ("[x + 1 for x in [1, 2] if x > 0]", "list[int]"),
        ("{x for x in 'abc'}", "set[str]"),
        ("(x for x in [1, 2])", "AsyncIterator[int]"),
        ("{x: x + 1 for x in [1, 2]}", "dict[int, int]"),
        ("[y for x in [[1]] for y in x]", "list[int]"),
        ("[x for x in {'x': 1}]", "list[str]"),
        ("[x for x in (1, 'x')]", "list[int | str]"),
        ("[x for x in [1] if x]", "list[int]"),
    ],
)
def test_container_results(text: str, expected: str) -> None:
    """Infer original displays and queries without constructing runtime values."""
    result = analyze_expression(text)
    assert not result.diagnostics
    assert describe_type(result.expression_types[0].type) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("codes[0]", "int"),
        ("codes[0:1]", "list[int]"),
        ("codes[window]", "list[int]"),
        ("things[window]", "tuple[str, Ellipsis]"),
        ("data[window]", "bytearray"),
        ("codes[None:1:True]", "list[int]"),
        ("opaque['x':]", "Unknown"),
        ('flags["enabled"]', "bool"),
        ("[x for x in choice]", "list[int | str]"),
        ("[x for x in opaque]", "list[Unknown]"),
        ("(0, *things)", "tuple[int | str, Ellipsis]"),
        ("{**opaque}", "dict[Unknown, Unknown]"),
        ("opaque[0]", "Unknown"),
    ],
)
def test_host_container_types(text: str, expected: str) -> None:
    """Read Python generic annotations from a snapshot alone."""
    environment = TypeEnvironment()
    environment.define_variable("codes", list[int])
    environment.define_variable("window", slice)
    environment.define_variable("data", bytearray)
    environment.define_variable("flags", dict[str, bool])
    environment.define_variable("choice", list[int] | list[str])
    environment.define_variable("things", tuple[str, ...])
    environment.define_variable("opaque", object)
    result = analyze_expression(text, environment=environment.freeze())
    assert not result.diagnostics
    assert describe_type(result.expression_types[0].type) == expected


@pytest.mark.parametrize("text", ["[1]['x']", "[1][1, 2]", "'s'[None]", "None[0]", "{1}[1]"])
def test_invalid_subscripts_point_to_the_key(text: str) -> None:
    """Reject only known bad combinations and leave an unknown result."""
    result = analyze_expression(text)
    assert result.expression_types[0].type.kind == "unknown"
    (issue,) = result.diagnostics
    assert issue.code == "LCL153192" and issue.actual_type
    assert issue.span and issue.span.start.offset == text.rindex("[") + 1


@pytest.mark.parametrize("text", ["[1]['a':]", "'s'[:1.5]", "(1,2)[::1.5]"])
def test_invalid_slice_bounds(text: str) -> None:
    """Locate the first incompatible bound within a sequence slice."""
    result = analyze_expression(text)
    assert result.expression_types[0].type.kind == "unknown"
    (issue,) = result.diagnostics
    assert issue.code == "LCL153192" and issue.actual_type in {"float", "str"}
    assert issue.span and text[issue.span.start.offset : issue.span.end.offset] in {"'a'", "1.5"}

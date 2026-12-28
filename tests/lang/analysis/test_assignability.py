"""Verify assignment diagnostics and type relationships independent of call binding."""

import pytest

from lclang.lang import parse_expression
from lclang.lang.analysis.assignability import check_assignment
from lclang.lang.analysis.type_compatibility import (
    NONE,
    UNKNOWN,
    make_generic,
    make_named,
    make_union,
)
from lclang.lang.analysis.type_matching import accepts_type, project_arguments
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor
from tests.lang.analysis.call_fixtures import (
    BOOLEAN,
    INTEGER,
    PAIR,
    ROWS,
    TEXT,
    get_text,
    make_callback,
    read_type,
)

STRINGS = make_generic("list", TEXT)
MAPPING = make_generic("Mapping", TEXT, INTEGER)
ELLIPSIS = make_named("Ellipsis")
ALLOWED = TypeDescriptor("literal", literals=(1, -2, "x"))


@pytest.mark.parametrize(
    ("source", "expected", "part"),
    [
        ('["python",123]', STRINGS, "123"),
        ('["python",123]', make_union((STRINGS, NONE)), "123"),
        ('[["x"],["y",True]]', make_generic("list", STRINGS), "True"),
        ('{"x":"oops"}', MAPPING, '"oops"'),
        ("{1:2}", MAPPING, "1"),
        ('{"x":1,"b":[0,1]}', make_generic("dict", TEXT, make_union((INTEGER, STRINGS))), "0"),
        ('{1,"x"}', make_generic("set", INTEGER), '"x"'),
        ("(1,2)", PAIR, "2"),
        ("(1,)", PAIR, "(1,)"),
        ('(1,"x")', make_generic("tuple", INTEGER, ELLIPSIS), '"x"'),
        ("[*rows]", STRINGS, "[*rows]"),
        ("{**kw}", make_generic("dict", TEXT, TEXT), "{**kw}"),
        ("rows", STRINGS, "rows"),
        ("True", ALLOWED, "True"),
        ("1", BOOLEAN, "1"),
        ("text", ALLOWED, "text"),
    ],
)
def test_assignment_identifies_incompatible_source(
    source: str, expected: TypeDescriptor, part: str
) -> None:
    """Pinpoint bad elements and fall back to the display for unresolved spreads."""
    node = parse_expression(source)
    issues = check_assignment(node, read_type(node), expected, read_type)
    assert get_text(source, issues[0].node) == part
    assert all(issue.kind == "argument_type_mismatch" and not issue.warning for issue in issues)


@pytest.mark.parametrize("source", ['"x"', "1", "-2"])
def test_literal_assignment_uses_source_constant(source: str) -> None:
    """Check signed scalar values without evaluating syntax."""
    node = parse_expression(source)
    assert check_assignment(node, read_type(node), ALLOWED, read_type) == ()


def test_nested_literal_assignment_can_refine_widened_types() -> None:
    """Validate literal display elements after their inferred types have widened."""
    node = parse_expression('[1,-2,"x"]')
    expected = make_generic("list", ALLOWED)
    assert check_assignment(node, read_type(node), expected, read_type) == ()


@pytest.mark.parametrize(
    ("actual", "expected"),
    [
        (make_named("Path"), make_generic("PathLike", TEXT)),
        (make_generic("AsyncGenerator", INTEGER, NONE), make_generic("AsyncIterable", INTEGER)),
        (make_named("AsyncIterator"), make_generic("AsyncIterable", INTEGER)),
        (make_generic("Generator", TEXT, NONE, NONE), make_generic("Iterable", TEXT)),
        (make_generic("frozenset", INTEGER), make_generic("Set", INTEGER)),
        (make_generic("Set", INTEGER), make_generic("Iterable", INTEGER)),
        (make_named("bytes"), make_generic("Sequence", INTEGER)),
        (make_generic("dict", TEXT, INTEGER), make_generic("Reversible", TEXT)),
        (make_named("list"), ROWS),
        (ROWS, make_named("list")),
        (ROWS, make_named("Sized")),
        (INTEGER, make_named("float")),
        (INTEGER, make_named("object")),
        (TypeDescriptor("literal", literals=(1,)), ALLOWED),
        (TypeDescriptor("literal", literals=(1,)), INTEGER),
        (make_callback(UNKNOWN, INTEGER), make_callback(TEXT, INTEGER)),
    ],
)
def test_accept_projected_or_wider_target_types(
    actual: TypeDescriptor, expected: TypeDescriptor
) -> None:
    """Allow compatible protocol projections and expected widening."""
    assert accepts_type(actual, expected)


@pytest.mark.parametrize(
    ("actual", "expected"),
    [
        (TEXT, make_generic("list", TEXT)),
        (INTEGER, make_named("Sized")),
        (TypeDescriptor("literal", literals=(True,)), ALLOWED),
        (make_generic("dict", INTEGER, INTEGER), MAPPING),
        (make_callback(TEXT, INTEGER), make_callback(INTEGER, INTEGER)),
        (make_callback(TEXT, INTEGER), make_callback(TEXT, TEXT)),
    ],
)
def test_reject_incompatible_arguments(actual: TypeDescriptor, expected: TypeDescriptor) -> None:
    """Reject mismatched element types and callback parameters."""
    assert not accepts_type(actual, expected)


def test_callback_shape_considers_required_keyword_only_and_variadic_arguments() -> None:
    """Require callbacks that accept exactly the planned positional call."""

    def callback(*parameters: ParameterSpec) -> TypeDescriptor:
        return TypeDescriptor("callable", signatures=(CallableSignature(parameters, BOOLEAN),))

    required = make_callback(INTEGER, BOOLEAN)
    extra = ParameterSpec("extra", TEXT)
    varargs = callback(ParameterSpec("args", INTEGER, kind="var_positional"))
    assert accepts_type(varargs, required)
    assert accepts_type(required, varargs)
    assert not accepts_type(callback(), required)
    assert not accepts_type(callback(ParameterSpec("x", INTEGER), extra), required)
    assert not accepts_type(callback(ParameterSpec("x", INTEGER, kind="keyword_only")), required)


def test_tuple_projection_collects_distinct_element_types() -> None:
    """Keep each tuple item as a possible value in a variadic projection."""
    target = make_generic("tuple", TEXT, ELLIPSIS)
    assert project_arguments(PAIR, target) == (make_union((INTEGER, TEXT)), ELLIPSIS)


def test_generic_classes_and_instances_are_not_interchangeable() -> None:
    """Matching a constructor name does not make the class a container instance."""
    expected = make_generic("Box", INTEGER)
    assert not accepts_type(TypeDescriptor("class", name="Box"), expected)
    assert accepts_type(expected, TypeDescriptor("instance", name="Box"))


def test_multi_value_literal_can_satisfy_multiple_union_branches() -> None:
    """Distribute scalar alternatives before matching each expected branch."""
    string = TypeDescriptor("literal", literals=("x",))
    assert accepts_type(ALLOWED, make_union((INTEGER, string)))
    assert not accepts_type(ALLOWED, make_union((BOOLEAN, string)))


@pytest.mark.parametrize("source", ["-0.5", "+0.5"])
def test_signed_float_literal(source: str) -> None:
    """Distinguish positive and negative float constants from nonliteral expressions."""
    expected = TypeDescriptor("literal", literals=(-0.5, 0.5))
    value = parse_expression(source)
    assert not check_assignment(value, read_type(value), expected, read_type)


def test_signed_boolean_is_not_an_integer_literal() -> None:
    """Reserve literal matching for numbers written as numbers."""
    value = parse_expression("+True")
    (issue,) = check_assignment(value, INTEGER, ALLOWED, read_type)
    assert issue.node is value

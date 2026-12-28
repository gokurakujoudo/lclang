"""Check builtin operator inference against LCL results and unsupported operand pairs."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest

from lclang.error import LclEvaluationError
from lclang.lang import define_frame, parse_expression
from lclang.lang.analysis.operator_inference import infer_binary, infer_unary
from lclang.lang.analysis.type_compatibility import NONE, UNKNOWN, make_generic, make_named
from lclang.lang.ast import LclBinary, LclUnary
from lclang.lang.types import TypeDescriptor

INTEGER = make_named("int")
REAL = make_named("float")
TEXT = make_named("str")
ELLIPSIS = make_named("Ellipsis")
MIXED = TypeDescriptor("union", args=(INTEGER, TEXT))
HOST = TypeDescriptor("instance", name="TaskDependency")


def describe(value: object) -> TypeDescriptor:
    """Describe a scalar fixture independently of operator inference."""
    return NONE if value is None else make_named(type(value).__name__)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "left", "right"),
    [
        ("x + y", True, True),
        ("x / y", 2, 3),
        ("x // y", 7, 2.5),
        ("x % y", 7, 3),
        ("x + y", 5, Decimal("1.25")),
        ("x / y", Decimal("4"), 2),
        ("x * y", 2j, 2.5),
        ("x & y", True, False),
        ("x ^ y", 1, False),
        ("x << y", True, True),
        ("x >> y", 8, 1),
        ("x ** y", 7, False),
        ("x ** +2", 3, 2),
        ("x ** -2", 3, -2),
        ("x ** 2.0", -3, 2.0),
        ("(-2) ** 0.5", -2, 0.5),
        ("2 ** 0.5", 2, 0.5),
        ("x ** y", 1.2, -1),
        ("x % y", "%s", None),
        ("x % y", b"%d", 123),
        ("x + y", b"a", bytearray(b"b")),
        ("x + y", bytearray(b"a"), b"b"),
        ("x * y", "a", 2),
        ("x * y", 2, b"ab"),
        ("x + y", date(2026, 1, 1), timedelta(days=1)),
        ("x - y", datetime(2026, 1, 2), timedelta(days=1)),
        ("x + y", timedelta(days=1), datetime(2026, 1, 1)),
        ("x - y", date(2026, 1, 2), date(2026, 1, 1)),
        ("x - y", datetime(2026, 1, 2), datetime(2026, 1, 1)),
        ("x + y", timedelta(days=2), timedelta(days=1)),
        ("x % y", timedelta(days=3), timedelta(days=2)),
        ("x // y", timedelta(days=3), timedelta(days=2)),
        ("x / y", timedelta(days=3), timedelta(days=2)),
        ("x // y", timedelta(days=3), 2),
        ("x / y", timedelta(days=3), 1.5),
        ("x * y", timedelta(days=3), 0.5),
        ("x * y", 2, timedelta(days=3)),
    ],
)
async def test_scalar_results(source: str, left: object, right: object) -> None:
    """Known scalar operands yield the same types as the interpreter."""
    node = parse_expression(source)
    assert isinstance(node, LclBinary)
    inferred = infer_binary(node, describe(left), describe(right))
    async with define_frame(preset={"x": left, "y": right}) as frame:
        value = await frame.evaluate(source)
    assert inferred == describe(value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operator", "left", "right"),
    [
        ("@", 1, 2),
        ("|", 2.5, 1),
        (">>", 1, 2.0),
        ("%", 2j, 2),
        ("+", Decimal("1"), 2.0),
        ("-", 2j, Decimal("1")),
        ("+", None, 1),
        ("+", 1, "1"),
        ("+", date(2026, 1, 1), date(2026, 1, 1)),
        ("-", date(2026, 1, 1), datetime(2026, 1, 1)),
        ("+", time(1), timedelta(hours=1)),
        ("-", timedelta(days=1), date(2026, 1, 1)),
        ("*", timedelta(days=1), timedelta(days=2)),
        ("//", timedelta(days=1), 1.5),
        ("*", "x", 2.0),
        ("+", [1], (2,)),
        ("+", {1}, {2}),
    ],
)
async def test_invalid_builtin_pairs(operator: str, left: object, right: object) -> None:
    """Report a mismatch only when both known operands reject the operation."""
    source = f"x {operator} y"
    node = parse_expression(source)
    assert isinstance(node, LclBinary)
    assert infer_binary(node, describe(left), describe(right)) is None
    async with define_frame(preset={"x": left, "y": right}) as frame:
        with pytest.raises(LclEvaluationError) as failure:
            await frame.evaluate(source)
        assert isinstance(failure.value.__cause__, TypeError)


@pytest.mark.parametrize(
    ("source", "operand", "expected"),
    [
        ("not x", UNKNOWN, make_named("bool")),
        ("not x", NONE, make_named("bool")),
        ("~x", HOST, UNKNOWN),
        ("-x", make_named("Quality"), UNKNOWN),
        ("+x", make_named("bool"), INTEGER),
        ("~x", INTEGER, INTEGER),
        ("-x", REAL, REAL),
        ("+x", make_named("timedelta"), make_named("timedelta")),
        ("~x", REAL, None),
        ("-x", TEXT, None),
        ("+x", NONE, None),
    ],
)
def test_unary_result(
    source: str, operand: TypeDescriptor, expected: TypeDescriptor | None
) -> None:
    """Truth tests always produce bool, and integer signs promote bool to int."""
    node = parse_expression(source)
    assert isinstance(node, LclUnary)
    assert infer_unary(node, operand) == expected


@pytest.mark.parametrize(
    ("source", "left", "right", "expected"),
    [
        ("x & y", HOST, INTEGER, UNKNOWN),
        ("x | y", INTEGER, HOST, UNKNOWN),
        ("x @ y", UNKNOWN, INTEGER, UNKNOWN),
        ("x + y", INTEGER, UNKNOWN, UNKNOWN),
        ("x ** -y", INTEGER, INTEGER, TypeDescriptor("union", args=(INTEGER, REAL))),
        ("x ** y", REAL, REAL, TypeDescriptor("union", args=(REAL, make_named("complex")))),
        (
            "x + y",
            make_generic("list", INTEGER),
            make_generic("list", TEXT),
            make_generic("list", MIXED),
        ),
        (
            "x + y",
            make_generic("tuple", INTEGER),
            make_generic("tuple", TEXT),
            make_generic("tuple", INTEGER, TEXT),
        ),
        (
            "x + y",
            make_generic("tuple", INTEGER, ELLIPSIS),
            make_generic("tuple", TEXT),
            make_generic("tuple", MIXED, ELLIPSIS),
        ),
        (
            "x * y",
            make_generic("tuple", INTEGER, TEXT),
            INTEGER,
            make_generic("tuple", MIXED, ELLIPSIS),
        ),
        (
            "x | y",
            make_generic("dict", TEXT, INTEGER),
            make_generic("dict", TEXT, TEXT),
            make_generic("dict", TEXT, MIXED),
        ),
        ("x | y", make_named("dict"), make_named("dict"), make_generic("dict", UNKNOWN, UNKNOWN)),
        (
            "x ^ y",
            make_generic("frozenset", INTEGER),
            make_generic("set", TEXT),
            make_generic("frozenset", MIXED),
        ),
        (
            "x - y",
            make_generic("set", INTEGER),
            make_generic("set", TEXT),
            make_generic("set", INTEGER),
        ),
    ],
)
def test_structural_results(
    source: str, left: TypeDescriptor, right: TypeDescriptor, expected: TypeDescriptor
) -> None:
    """Keep generic arguments and widen results when a runtime expression can vary."""
    node = parse_expression(source)
    assert isinstance(node, LclBinary)
    assert infer_binary(node, left, right) == expected

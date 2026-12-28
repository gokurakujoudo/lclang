"""Infer builtin operator results from the operand types and literal signs.

Defines ``get_builtin_name``, ``infer_unary``, ``get_literal_number``, ``infer_power``,
``infer_numeric``, ``infer_temporal``, ``infer_sequence``, ``infer_binary``.
"""

from lclang.lang.analysis.type_compatibility import (
    NONE,
    UNKNOWN,
    make_generic,
    make_named,
    make_union,
)
from lclang.lang.ast import LclAstNode, LclBinary, LclConstant, LclUnary
from lclang.lang.types import TypeDescriptor

# These unitless names follow the Python operators used by the LCL evaluator.
# Only closed groups can rule out an operation without consulting host metadata.
INTEGRAL = ("bool", "int")
REAL = (*INTEGRAL, "float")
NUMERIC = (*REAL, "complex", "Decimal")
TEMPORAL = ("date", "datetime", "time", "timedelta")
BINARY_TEXT = ("bytes", "bytearray")
SEQUENCES = ("str", *BINARY_TEXT, "list", "tuple")
SETS = ("set", "frozenset")
BUILTINS = (*NUMERIC, *TEMPORAL, *SEQUENCES, *SETS, "dict", "range", "slice")


def get_builtin_name(value: TypeDescriptor) -> str:
    """Distinguish known builtin operands from open or host-defined types.

    :param value: A single operand alternative.
    :returns: Its builtin name, or an empty string for an open type.
    """
    if value == NONE:
        return "None"
    if value.kind in ("named", "generic") and value.name in BUILTINS:
        return value.name
    return ""


def infer_unary(node: LclUnary, operand: TypeDescriptor) -> TypeDescriptor | None:
    """Infer a unary result without invoking the operand's Python methods.

    :param node: Operator and unevaluated expression.
    :param operand: Single input type.
    :returns: The result, unknown for an open operand, or None for a type error.
    """
    if node.operator == "not":
        return make_named("bool")
    name = get_builtin_name(operand)
    if not name:
        return UNKNOWN
    if name in INTEGRAL:
        return make_named("int")
    if node.operator != "~" and name in (*NUMERIC, "timedelta"):
        return operand
    return None


def get_literal_number(node: LclAstNode) -> int | float | None:
    """Read a signed numeric literal without evaluating an expression.

    :param node: Base or exponent expression.
    :returns: The literal value, or None if the sign or magnitude is unknown.
    """
    if isinstance(node, LclUnary) and node.operator in ("+", "-"):
        value = get_literal_number(node.operand)
        if value is not None:
            return -value if node.operator == "-" else value
    if isinstance(node, LclConstant) and (type(node.value) is int or type(node.value) is float):
        return node.value
    return None


def infer_power(node: LclBinary, left: str, right: str) -> TypeDescriptor:
    """Account for negative exponents and fractional powers of negative bases.

    :param node: Exponentiation expression.
    :param left: Real base type.
    :param right: Real exponent type.
    :returns: The possible result types for these signs and numeric domains.
    """
    exponent = get_literal_number(node.right)
    real = make_named("float")
    if left in INTEGRAL and right in INTEGRAL:
        integer = make_named("int")
        if right == "bool":
            return integer
        if exponent is None:
            return make_union((integer, real))
        return real if exponent < 0 else integer
    base = get_literal_number(node.left)
    if (
        right == "float"
        and left != "bool"
        and (base is None or base < 0)
        and (exponent is None or not exponent.is_integer())
    ):
        imaginary = make_named("complex")
        if base is None or exponent is None:
            return make_union((real, imaginary))
        return imaginary
    return real


def infer_numeric(node: LclBinary, left: str, right: str) -> TypeDescriptor | None:
    """Apply Python's numeric promotion rules to two known numbers.

    :param node: Arithmetic, shift or bitwise expression.
    :param left: Left numeric type.
    :param right: Right numeric type.
    :returns: Promoted type or None for an unsupported pair.
    """
    op = node.operator
    if op == "@":
        return None
    if op in ("<<", ">>", "&", "|", "^"):
        if left not in INTEGRAL or right not in INTEGRAL:
            return None
        boolean = left == right == "bool" and op in ("&", "|", "^")
        return make_named("bool" if boolean else "int")
    if "Decimal" in (left, right):
        return (
            None
            if "float" in (left, right) or "complex" in (left, right)
            else make_named("Decimal")
        )
    if "complex" in (left, right):
        return None if op in ("//", "%") else make_named("complex")
    if op == "**":
        return infer_power(node, left, right)
    return make_named("float" if op == "/" or "float" in (left, right) else "int")


def infer_temporal(op: str, left: str, right: str) -> TypeDescriptor | None:
    """Distinguish dates, differences and ratios of durations.

    :param op: Source spelling of the binary operator.
    :param left: Left operand type.
    :param right: Right operand type.
    :returns: The resulting date, duration or number, or None for an invalid operation.
    """
    if left == right == "timedelta":
        if op in ("+", "-", "%"):
            return make_named("timedelta")
        if op in ("/", "//"):
            return make_named("float" if op == "/" else "int")
    if op == "-" and left == right and left in ("date", "datetime"):
        return make_named("timedelta")
    if left == "timedelta" and op in ("+", "*"):
        left, right = right, left
    if right == "timedelta":
        if left in ("date", "datetime") and op in ("+", "-"):
            return make_named(left)
        if left in REAL and op == "*":
            return make_named("timedelta")
    if left == "timedelta" and (op == "/" and right in REAL or op == "//" and right in INTEGRAL):
        return make_named("timedelta")
    return None


def infer_sequence(left: TypeDescriptor, right: TypeDescriptor | None) -> TypeDescriptor:
    """Join sequence shapes, widening tuples for an unknown repetition count.

    :param left: Sequence to repeat or concatenate.
    :param right: Second sequence, or None for repetition.
    :returns: The result shape, preserving fixed positions when possible.
    """
    if left.name == "tuple":
        ellipsis = make_named("Ellipsis")
        args = (*left.args, *(right.args if right else ()))
        if right and left.args and right.args and ellipsis not in args:
            return make_generic("tuple", *args)
        item = make_union(a for a in args if a != ellipsis)
        return make_generic("tuple", item, ellipsis)
    if right and left.name == "list":
        return make_generic("list", make_union((*left.args, *right.args)))
    return left


def infer_binary(
    node: LclBinary, left: TypeDescriptor, right: TypeDescriptor
) -> TypeDescriptor | None:
    """Infer a result for one pair of operand alternatives.

    :param node: Binary expression whose operands remain unevaluated.
    :param left: Single left type.
    :param right: Single right type.
    :returns: The result, unknown for an open operand, or None for a type error.
    """
    op = node.operator
    a, b = get_builtin_name(left), get_builtin_name(right)
    if not a or not b:
        return UNKNOWN
    if a in NUMERIC and b in NUMERIC:
        return infer_numeric(node, a, b)
    if op == "%" and a in ("str", *BINARY_TEXT):
        return left
    if a in TEMPORAL or b in TEMPORAL:
        return infer_temporal(op, a, b)
    if op == "+" and a in SEQUENCES and (a == b or a in BINARY_TEXT and b in BINARY_TEXT):
        return infer_sequence(left, right)
    if op == "*":
        if a in INTEGRAL and b in SEQUENCES:
            return infer_sequence(right, None)
        if a in SEQUENCES and b in INTEGRAL:
            return infer_sequence(left, None)
    if a in SETS and b in SETS:
        if op == "-":
            return left
        if op in ("|", "&", "^"):
            return make_generic(a, make_union((*left.args, *right.args)))
    if op == "|" and a == b == "dict":
        if len(left.args) == len(right.args) == 2:
            pairs = zip(left.args, right.args, strict=True)
            return make_generic("dict", *(make_union(pair) for pair in pairs))
        return make_generic("dict", UNKNOWN, UNKNOWN)
    return None

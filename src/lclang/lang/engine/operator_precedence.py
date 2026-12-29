"""Arithmetic precedence for the expression parser and source printer.

Defines ``BINARY_PRECEDENCE``, ``UNARY_PRECEDENCE`` and ``RIGHT_ASSOCIATIVE``.
"""

from lclang.lang.ast.operator_nodes import BinaryOperator

# Unitless ranks follow the LCL expression grammar. Binary operators bind more
# tightly than comparisons (45). Leaving gaps permits a stricter child threshold.
BINARY_PRECEDENCE = {
    BinaryOperator.BIT_OR: 50,
    BinaryOperator.BIT_XOR: 55,
    BinaryOperator.BIT_AND: 60,
    BinaryOperator.LEFT_SHIFT: 65,
    BinaryOperator.RIGHT_SHIFT: 65,
    BinaryOperator.ADD: 70,
    BinaryOperator.SUBTRACT: 70,
    BinaryOperator.MULTIPLY: 75,
    BinaryOperator.MATRIX_MULTIPLY: 75,
    BinaryOperator.TRUE_DIVIDE: 75,
    BinaryOperator.FLOOR_DIVIDE: 75,
    BinaryOperator.MODULO: 75,
    BinaryOperator.POWER: 85,
}

# Unary signs bind between multiplication and exponentiation. Only power groups
# from the right, so "a ** b ** c" keeps the second power in the right operand.
UNARY_PRECEDENCE = 80
RIGHT_ASSOCIATIVE = frozenset({BinaryOperator.POWER})

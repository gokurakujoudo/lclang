"""Shared renderer types and precedence thresholds.

Defines ``Render``, ``RenderResult``, ``CONDITIONAL_PRECEDENCE`` and ``COALESCE_PRECEDENCE``.
"""

from collections.abc import Callable

from lclang.lang.ast import LclAstNode

type Render = Callable[[LclAstNode, int], str]
type RenderResult = tuple[str, int]

# Unitless ranks follow the parser's logical grammar. A conditional can contain
# another conditional after "else". Nonconditional positions start at "??".
CONDITIONAL_PRECEDENCE = 10
COALESCE_PRECEDENCE = 20

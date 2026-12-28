"""Call analysis records shared by argument binding, checking and editor queries.

Defines ``CallIssue``, ``BoundArgument``, ``CallResolution`` and ``ReadType``.
"""

from collections.abc import Callable
from dataclasses import dataclass

from lclang.lang.ast import LclAstNode
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor

type ReadType = Callable[[LclAstNode], TypeDescriptor]


@dataclass(frozen=True, slots=True)
class CallIssue:
    """Identify a failed binding or an incompatible expression.

    :param kind: Diagnostic category, independent of its display text.
    :param node: Most specific source node that explains the issue.
    :param parameter_name: Corresponding parameter, when known.
    :param expected: Required type at that node.
    :param actual: Inferred type at that node.
    :param warning: Whether an explicit compatibility policy permits this argument.
    """

    kind: str
    node: LclAstNode
    parameter_name: str | None = None
    expected: TypeDescriptor | None = None
    actual: TypeDescriptor | None = None
    warning: bool = False


@dataclass(frozen=True, slots=True)
class BoundArgument:
    """Connect one supplied value to a parameter after unpacking.

    :param argument_index: Zero-based wrapper index in the source call.
    :param value: Expression that supplied this value.
    :param parameter_index: Zero-based parameter index in the signature.
    :param parameter: Expected parameter after specialization.
    :param actual: Supplied type, including the item type for a known tuple spread.
    """

    argument_index: int
    value: LclAstNode
    parameter_index: int
    parameter: ParameterSpec
    actual: TypeDescriptor


@dataclass(frozen=True, slots=True)
class CallResolution:
    """Retain the results and argument context of an overload search.

    :param return_type: Union of the best results, or unknown when no candidate matches.
    :param signatures: Specialized candidates in declaration order.
    :param matched_indices: Zero-based indices of the best compatible overloads.
    :param active_signature: Unique winning index, or None for ambiguity or failure.
    :param arguments: Bindings of the best candidate, including known spread elements.
    :param issues: Binding and type problems for this call.
    """

    return_type: TypeDescriptor
    signatures: tuple[CallableSignature, ...]
    matched_indices: tuple[int, ...]
    active_signature: int | None
    arguments: tuple[BoundArgument, ...]
    issues: tuple[CallIssue, ...]

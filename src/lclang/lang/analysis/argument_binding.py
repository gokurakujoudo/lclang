"""Bind source arguments without invoking the callable or iterating runtime objects.

Defines ``SuppliedValue``, ``CallInputs``, ``expand_arguments``, ``expand_positional``,
``expand_keywords`` and ``bind_arguments``.
"""

from dataclasses import dataclass, field

from lclang.lang.analysis.call_results import BoundArgument, CallIssue, ReadType
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_generic, make_named
from lclang.lang.ast import (
    LclAstNode,
    LclCall,
    LclConstant,
    LclDict,
    LclKeyValue,
    LclKeywordArgument,
    LclList,
    LclPositionalArgument,
    LclStarArgument,
    LclStarred,
    LclTuple,
)
from lclang.lang.types import CallableSignature, TypeDescriptor


@dataclass(frozen=True, slots=True)
class SuppliedValue:
    """Keep one known value and its original call position.

    :param index: Zero-based call argument index.
    :param node: Value expression or fixed tuple spread.
    :param actual: Type of this argument.
    :param name: Explicit keyword, if any.
    """

    index: int
    node: LclAstNode
    actual: TypeDescriptor
    name: str | None = None


@dataclass(slots=True)
class CallInputs:
    """Collect known values and mark the limits of static expansion.

    :param positional: Positional values in order, with None for unknown lengths.
    :param keywords: Explicitly provided keyword arguments.
    :param open_keywords: Whether a mapping might provide more keyword arguments.
    :param issues: Errors independent of the chosen signature.
    """

    positional: list[SuppliedValue | None] = field(default_factory=list[SuppliedValue | None])
    keywords: list[SuppliedValue] = field(default_factory=list[SuppliedValue])
    open_keywords: bool = False
    issues: list[CallIssue] = field(default_factory=list[CallIssue])


def expand_arguments(call: LclCall, infer: ReadType) -> CallInputs:
    """Expand syntax common to all candidate signatures once.

    :param call: Parsed source call.
    :param infer: Read an expression's static type.
    :returns: Known arguments and any uncertain expansion boundaries.
    """
    inputs = CallInputs()
    for index, arg in enumerate(call.arguments):
        value = arg.value
        if isinstance(arg, LclPositionalArgument):
            inputs.positional.append(SuppliedValue(index, value, infer(value)))
        elif isinstance(arg, LclKeywordArgument):
            inputs.keywords.append(SuppliedValue(index, value, infer(value), arg.name))
        elif isinstance(arg, LclStarArgument):
            expand_positional(inputs, index, value, infer)
        else:
            expand_keywords(inputs, index, value, infer)
    return inputs


def expand_positional(inputs: CallInputs, index: int, value: LclAstNode, infer: ReadType) -> None:
    """Expand displays and fixed tuples, retaining a gap for dynamic iterables.

    :param inputs: Current call inputs.
    :param index: Index of the original star argument.
    :param value: Expression after the star.
    :param infer: Read the type of a child expression.
    """
    if isinstance(value, (LclTuple, LclList)):
        for item in value.elements:
            if isinstance(item, LclStarred):
                expand_positional(inputs, index, item.value, infer)
            else:
                inputs.positional.append(SuppliedValue(index, item, infer(item)))
        return
    actual = infer(value)
    if actual.name == "tuple" and actual.args and actual.args[-1].name != "Ellipsis":
        inputs.positional.extend(SuppliedValue(index, value, arg) for arg in actual.args)
        return
    inputs.positional.append(None)
    if actual.kind == "none" or actual.name in ("bool", "int", "float", "date", "datetime"):
        inputs.issues.append(
            CallIssue(
                "argument_type_mismatch",
                value,
                expected=make_generic("Iterable", UNKNOWN),
                actual=actual,
            )
        )


def expand_keywords(inputs: CallInputs, index: int, value: LclAstNode, infer: ReadType) -> None:
    """Extract literal keyword names and reject definite non-mappings or non-string keys.

    :param inputs: Current call inputs.
    :param index: Index of the original double-star argument.
    :param value: Mapping expression.
    :param infer: Read the type of a child expression.
    """
    text = make_named("str")
    if isinstance(value, LclDict):
        entries: dict[str, SuppliedValue] = {}
        for entry in value.entries:
            if isinstance(entry, LclKeyValue) and isinstance(entry.key, LclConstant):
                name = entry.key.value
                if type(name) is str:
                    entries[name] = SuppliedValue(index, entry.value, infer(entry.value), name)
                else:
                    inputs.issues.append(
                        CallIssue(
                            "argument_type_mismatch",
                            entry.key,
                            expected=text,
                            actual=infer(entry.key),
                        )
                    )
            else:
                inputs.open_keywords = True
                entries.clear()
        inputs.keywords.extend(entries.values())
        return
    inputs.open_keywords = True
    actual = infer(value)
    if actual.kind == "none" or actual.name in (
        "bool",
        "int",
        "float",
        "str",
        "bytes",
        "list",
        "tuple",
        "set",
    ):
        inputs.issues.append(
            CallIssue(
                "argument_type_mismatch",
                value,
                expected=make_generic("Mapping", text, UNKNOWN),
                actual=actual,
            )
        )


def bind_arguments(
    call: LclCall, inputs: CallInputs, signature: CallableSignature
) -> tuple[tuple[BoundArgument, ...], tuple[CallIssue, ...]]:
    """Bind fixed positions before keywords and reserve variadics for surplus values.

    :param call: Source node used for omitted required arguments.
    :param inputs: Expanded input collection.
    :param signature: One candidate with the receiver already bound.
    :returns: Known argument associations and definite binding errors.
    """
    parameters = signature.parameters
    positional: list[int] = []
    keywords: dict[str, int] = {}
    args = kwargs = None
    for index, parameter in enumerate(parameters):
        if parameter.kind in ("positional_only", "positional_or_keyword"):
            positional.append(index)
        if parameter.kind in ("keyword_only", "positional_or_keyword"):
            keywords[parameter.name] = index
        if parameter.kind == "var_positional":
            args = index
        if parameter.kind == "var_keyword":
            kwargs = index
    bound: list[BoundArgument] = []
    issues = inputs.issues.copy()
    used: set[int] = set()
    seen: set[str] = set()
    position = 0
    uncertain = False
    for item in (*inputs.positional, *inputs.keywords):
        if item is None:
            uncertain = True
            continue
        name = item.name
        if name is None:
            target = positional[position] if position < len(positional) else args
            position += 1
            if uncertain and target != args:
                continue
        else:
            target = keywords.get(name, kwargs)
            if name in seen or (target in used and target != kwargs):
                issues.append(CallIssue("argument_binding_conflict", item.node, name))
                continue
            seen.add(name)
        if target is None:
            issues.append(CallIssue("unexpected_argument", item.node, name))
            continue
        used.add(target)
        bound.append(BoundArgument(item.index, item.node, target, parameters[target], item.actual))
    if not issues:
        for index, parameter in enumerate(parameters):
            if not parameter.required or index in used:
                continue
            if (
                uncertain
                and index in positional
                or inputs.open_keywords
                and index in keywords.values()
            ):
                continue
            issues.append(CallIssue("missing_argument", call, parameter.name, parameter.type))
    return tuple(bound), tuple(issues)

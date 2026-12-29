"""Bind source arguments without invoking the callable or iterating runtime objects.

Defines ``SuppliedValue``, ``CallInputs``, ``expand_arguments``, ``expand_positional``,
``iter_keyword_entries``, ``expand_keywords``, ``get_spread_bounds`` and ``bind_arguments``.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field, replace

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
from lclang.lang.types.callable_signature import get_method_binding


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
    if isinstance(value, LclConstant) and isinstance(value.value, (str, bytes)):
        element = make_named("str" if isinstance(value.value, str) else "int")
        inputs.positional.extend(SuppliedValue(index, value, element) for _ in value.value)
        return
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


def iter_keyword_entries(value: LclAstNode) -> Iterator[LclAstNode]:
    """Walk nested dictionary unpacking in overwrite order.

    :param value: Expression supplied to a double-star operation.
    :returns: Key-value pairs or expressions for nonliteral mapping spreads.
    """
    if isinstance(value, LclDict):
        for entry in value.entries:
            if isinstance(entry, LclKeyValue):
                yield entry
            else:
                yield from iter_keyword_entries(entry.value)
    else:
        yield value


def expand_keywords(inputs: CallInputs, index: int, value: LclAstNode, infer: ReadType) -> None:
    """Extract literal keyword names and reject definite non-mappings or non-string keys.

    :param inputs: Current call inputs.
    :param index: Index of the original double-star argument.
    :param value: Mapping expression.
    :param infer: Read the type of a child expression.
    """
    text = make_named("str")
    entries: dict[str, SuppliedValue] = {}
    known: set[str] = set()
    for entry in iter_keyword_entries(value):
        if isinstance(entry, LclKeyValue) and isinstance(entry.key, LclConstant):
            name = entry.key.value
            if type(name) is str:
                entries[name] = SuppliedValue(index, entry.value, infer(entry.value), name)
                known.add(name)
            else:
                inputs.issues.append(
                    CallIssue(
                        "argument_type_mismatch", entry.key, expected=text, actual=infer(entry.key)
                    )
                )
            continue
        # A later mapping or computed key can replace a value but cannot remove its key.
        inputs.open_keywords = True
        for key in known:
            entries[key] = replace(entries[key], actual=UNKNOWN)
        known.clear()
        if isinstance(entry, LclKeyValue):
            continue
        actual = infer(entry)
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
                    entry,
                    expected=make_generic("Mapping", text, UNKNOWN),
                    actual=actual,
                )
            )
    inputs.keywords.extend(entries.values())


def get_spread_bounds(
    inputs: CallInputs,
    signature: CallableSignature,
    positional: list[int],
    variadic: bool,
) -> tuple[int, int, int | None]:
    """Bound the number of positional values supplied by dynamic iterables.

    :param inputs: Known values and open spreads.
    :param signature: Parameter modes and required slots.
    :param positional: Fixed positional parameter indices in declaration order.
    :param variadic: Whether surplus positions can enter a variadic parameter.
    :returns: Number of usable fixed slots and minimum and maximum dynamic lengths.
        A missing maximum means that the variadic tail remains reachable.
    """
    names = {item.name for item in inputs.keywords}
    capacity = len(positional)
    required = 0
    for offset, index in enumerate(positional):
        parameter = signature.parameters[index]
        only = parameter.kind == "positional_only"
        if not only and parameter.name in names:
            capacity = offset
            break
        if parameter.required and (only or not inputs.open_keywords):
            required += 1
    count = sum(item is not None for item in inputs.positional)
    maximum = None if variadic and capacity == len(positional) else capacity - count
    return capacity, max(0, required - count), maximum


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
    reserved = get_method_binding(signature).bound_keyword
    seen: set[str] = {reserved} if reserved is not None else set()
    position = 0
    uncertain = False
    gaps = inputs.positional.count(None)
    capacity, minimum, maximum = get_spread_bounds(inputs, signature, positional, args is not None)
    for item in (*inputs.positional, *inputs.keywords):
        if item is None:
            uncertain = True
            gaps -= 1
            continue
        name = item.name
        if name is None:
            target = positional[position] if position < len(positional) else args
            position += 1
            if uncertain and target is not None and target != args:
                used.add(target)
                # Before the last gap a later iterable can supply every missing position.
                shift = 0 if gaps else minimum
                if shift != maximum:
                    continue
                target = positional[position - 1 + shift]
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
                and index in positional[:capacity]
                or inputs.open_keywords
                and index in keywords.values()
            ):
                continue
            issues.append(CallIssue("missing_argument", call, parameter.name, parameter.type))
    return tuple(bound), tuple(issues)

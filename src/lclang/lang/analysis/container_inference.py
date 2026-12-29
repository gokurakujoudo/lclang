"""Container display, iteration and subscription types.

Defines ``ASYNC_ITERABLES``, ``infer_item``, ``infer_sequence``, ``infer_dictionary``,
``get_integer_index`` and ``infer_index``.
"""

from collections.abc import Callable

from lclang.lang.analysis.member_resolution import expand_literals
from lclang.lang.analysis.operator_inference import NUMERIC, TEMPORAL, get_builtin_name
from lclang.lang.analysis.type_compatibility import (
    UNKNOWN,
    get_alternatives,
    make_generic,
    make_named,
    make_union,
)
from lclang.lang.ast import (
    LclAstNode,
    LclConstant,
    LclDict,
    LclDictComprehension,
    LclKeyValue,
    LclList,
    LclSet,
    LclSlice,
    LclStarred,
    LclTuple,
    LclUnary,
)
from lclang.lang.types import TypeDescriptor

# These unitless collections.abc names all place the yielded item first.
# Keep them distinct from the synchronous protocols accepted by Python builtins.
ASYNC_ITERABLES = ("AsyncIterable", "AsyncIterator", "AsyncGenerator")


def infer_item(value: TypeDescriptor) -> TypeDescriptor:
    """Determine the item yielded by a structural iterable.

    :param value: Type of the expression being iterated.
    :returns: Possible items, including dictionary keys and sequence elements.
    """
    if value.kind == "union":
        return make_union(infer_item(option) for option in get_alternatives(value))
    if value.name == "str":
        return make_named("str")
    if value.name in ("bytes", "bytearray", "range"):
        return make_named("int")
    if value.name == "tuple":
        return make_union(arg for arg in value.args if arg.name != "Ellipsis")
    if value.args and value.name in (
        "list",
        "set",
        "dict",
        "frozenset",
        "Iterator",
        "Iterable",
        "Generator",
        "Set",
        "Reversible",
        *ASYNC_ITERABLES,
        "Sequence",
        "Mapping",
    ):
        return value.args[0]
    return UNKNOWN


def infer_sequence(
    node: LclList | LclSet | LclTuple,
    read: Callable[[LclAstNode], TypeDescriptor],
) -> TypeDescriptor:
    """Keep fixed tuple positions until a spread introduces an unknown length.

    :param node: Sequence or set display.
    :param read: Retrieve the type of an element from the current pass.
    :returns: Parameterized collection type or an empty tuple.
    """
    items: list[TypeDescriptor] = []
    variadic = False
    for element in node.elements:
        if isinstance(element, LclStarred):
            spread = read(element.value)
            if spread.name == "tuple" and spread.args and spread.args[-1].name != "Ellipsis":
                items.extend(spread.args)
            else:
                items.append(infer_item(spread))
                variadic = True
        else:
            items.append(read(element))
    if isinstance(node, LclTuple):
        if variadic:
            return make_generic("tuple", make_union(items), make_named("Ellipsis"))
        return make_generic("tuple", *items) if items else make_named("tuple")
    return make_generic("list" if isinstance(node, LclList) else "set", make_union(items))


def infer_dictionary(
    node: LclDict | LclDictComprehension,
    read: Callable[[LclAstNode], TypeDescriptor],
) -> TypeDescriptor:
    """Combine key and value types independently, including mapping spreads.

    :param node: Dictionary display or comprehension.
    :param read: Retrieve the type of each child.
    :returns: A dictionary with separate key and value arguments.
    """
    keys: list[TypeDescriptor] = []
    values: list[TypeDescriptor] = []
    for entry in node.entries if isinstance(node, LclDict) else (node.entry,):
        if isinstance(entry, LclKeyValue):
            keys.append(read(entry.key))
            values.append(read(entry.value))
        else:
            for spread in get_alternatives(read(entry.value)):
                if spread.name in ("dict", "Mapping") and len(spread.args) == 2:
                    keys.append(spread.args[0])
                    values.append(spread.args[1])
                else:
                    keys.append(UNKNOWN)
                    values.append(UNKNOWN)
    return make_generic("dict", make_union(keys), make_union(values))


def get_integer_index(node: LclAstNode) -> int | None:
    """Read a signed integer token without evaluating an expression.

    :param node: Subscript expression.
    :returns: Its literal index, if known.
    """
    sign = 1
    if isinstance(node, LclUnary) and node.operator in ("+", "-"):
        sign = -1 if node.operator == "-" else 1
        node = node.operand
    if isinstance(node, LclConstant) and type(node.value) is int:
        return sign * node.value
    return None


def infer_index(
    value: TypeDescriptor, key: TypeDescriptor, index: LclAstNode
) -> TypeDescriptor | None:
    """Apply one known index to one alternative of the container.

    :param value: Non-union container descriptor.
    :param key: One possible key type.
    :param index: Syntax used to distinguish slices and literal tuple positions.
    :returns: Result type or None for a definite indexing error.
    """
    label = get_builtin_name(key)
    if value.name in ("dict", "Mapping") and len(value.args) == 2:
        if label in ("dict", "list", "set", "bytearray"):
            return None
        allowed = {get_builtin_name(t) for t in expand_literals(value.args[0])}
        if (
            label
            and "" not in allowed
            and label not in allowed
            and not (label in NUMERIC and allowed.intersection(NUMERIC))
        ):
            return None
        return value.args[1]
    if get_builtin_name(value) in ("None", *NUMERIC, *TEMPORAL, "set", "frozenset"):
        return None
    if value.name not in ("str", "bytes", "bytearray", "list", "tuple", "range", "Sequence"):
        return UNKNOWN
    if isinstance(index, LclSlice) or label == "slice":
        if value.name == "tuple":
            return make_generic("tuple", infer_item(value), make_named("Ellipsis"))
        return value
    if label not in ("", "int", "bool"):
        return None
    if value.name == "tuple" and value.args and value.args[-1].name != "Ellipsis":
        position = get_integer_index(index)
        if position is not None:
            if -len(value.args) <= position < len(value.args):
                return value.args[position]
            return UNKNOWN
    return infer_item(value)

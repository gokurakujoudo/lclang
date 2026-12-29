"""Construct named types, generic applications and unions for expression analysis.

Defines ``UNKNOWN``, ``NONE``, ``make_named``, ``make_generic``, ``get_alternatives``
and ``make_union``.
"""

from collections.abc import Iterable

from lclang.lang.types import TypeDescriptor

# These unitless type tags distinguish insufficient evidence from the concrete null value.
UNKNOWN = TypeDescriptor("unknown")
NONE = TypeDescriptor("none")


def make_named(name: str) -> TypeDescriptor:
    """Refer to a scalar or another known type by name.

    :param name: Stable type name.
    :returns: A detached named descriptor.
    """
    return TypeDescriptor("named", name=name)


def make_generic(name: str, *args: TypeDescriptor) -> TypeDescriptor:
    """Apply type arguments to a container.

    :param name: Generic constructor.
    :param args: Element or key and value types in order.
    :returns: A parameterized descriptor.
    """
    return TypeDescriptor("generic", name=name, args=args)


def get_alternatives(value: TypeDescriptor) -> tuple[TypeDescriptor, ...]:
    """Expand nested unions, keeping the order supplied by the host.

    :param value: Candidate descriptor.
    :returns: Its non-union alternatives.
    """
    if value.kind == "union":
        return tuple(item for arg in value.args for item in get_alternatives(arg))
    return (value,)


def make_union(items: Iterable[TypeDescriptor]) -> TypeDescriptor:
    """Combine evidence without losing a possible unknown alternative.

    :param items: Descriptors in the order in which they appeared.
    :returns: The distinct alternatives, a single type, or unknown for empty input.
    """
    unique = tuple(dict.fromkeys(item for value in items for item in get_alternatives(value)))
    if len(unique) > 1:
        return TypeDescriptor("union", args=unique)
    return unique[0] if unique else UNKNOWN

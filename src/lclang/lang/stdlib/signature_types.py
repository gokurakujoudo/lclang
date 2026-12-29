"""Shared types and bound signatures for the standard library.

Defines ``TEXT``, ``INTEGER``, ``BOOLEAN``, ``DATE``, ``NONE``, ``UNKNOWN``, ``ELLIPSIS``,
``ITEM``, ``KEY``, ``VALUE``, ``DEFAULT``, ``make_generic``, ``make_union``, ``make_callable``,
``make_positional``, ``make_method``, ``declare_function``, ``BINARY``, ``BYTE_ARRAY``
and ``TEXT_OR_BYTES``.
"""

from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
)

# Unitless references use the public descriptor vocabulary. Keep a missing value
# distinct from an unknown type, and repeated tuple elements distinct from a fixed tuple.
TEXT = TypeDescriptor("named", name="str")
INTEGER = TypeDescriptor("named", name="int")
BOOLEAN = TypeDescriptor("named", name="bool")
DATE = TypeDescriptor("named", name="date")
NONE = TypeDescriptor("none")
UNKNOWN = TypeDescriptor("unknown")
ELLIPSIS = TypeDescriptor("named", name="Ellipsis")

# Unitless type variables link collection elements, mapping keys and values, and
# caller-supplied defaults to their results within each independent overload.
ITEM = TypeDescriptor("typevar", name="T")
KEY = TypeDescriptor("typevar", name="K")
VALUE = TypeDescriptor("typevar", name="V")
DEFAULT = TypeDescriptor("typevar", name="D")


def make_positional(name: str, value: TypeDescriptor, *, required: bool = True) -> ParameterSpec:
    """Describe an input for a callable that accepts a positional argument only.

    :param name: Display name for signature help.
    :param value: Input type.
    :param required: Whether callers must supply this argument.
    :returns: Positional-only parameter.
    """
    return ParameterSpec(name, value, kind="positional_only", required=required)


def make_generic(name: str, *arguments: TypeDescriptor) -> TypeDescriptor:
    """Describe a generic application in parameter order.

    :param name: Generic type name.
    :param arguments: Concrete types or type variables.
    :returns: Parameterized descriptor.
    """
    return TypeDescriptor("generic", name=name, args=arguments)


def make_union(*alternatives: TypeDescriptor) -> TypeDescriptor:
    """Keep alternatives in the order a caller should see them.

    :param alternatives: Accepted types.
    :returns: Union descriptor.
    """
    return TypeDescriptor("union", args=alternatives)


def make_callable(result: TypeDescriptor, *parameters: ParameterSpec) -> TypeDescriptor:
    """Describe one callback using the result visible after automatic awaiting.

    :param result: Value seen by LCL.
    :param parameters: Arguments supplied by the caller.
    :returns: A callable with a single signature.
    """
    return TypeDescriptor("callable", signatures=(CallableSignature(parameters, result),))


def declare_function(
    environment: TypeEnvironment, name: str, result: TypeDescriptor, *parameters: ParameterSpec
) -> None:
    """Register a function that has a single calling convention.

    :param environment: Destination for the validated declaration.
    :param name: Function name visible to LCL.
    :param result: Result type after automatic awaiting.
    :param parameters: Parameters in declaration order.
    """
    environment.define_function(name, signatures=(CallableSignature(parameters, result),))


def make_method(name: str, result: TypeDescriptor, *parameters: ParameterSpec) -> MemberSpec:
    """Describe a bound operation without a receiver parameter.

    :param name: Member accessed by the expression.
    :param result: Value seen by LCL.
    :param parameters: Arguments supplied by the caller.
    :returns: Member with a bound call signature.
    """
    return MemberSpec(name, make_callable(result, *parameters), kind="method")


# Unitless Python native types describe the text and binary inputs accepted by
# ord and by int with an explicit base, including a host-provided bytearray.
BINARY = TypeDescriptor("named", name="bytes")
BYTE_ARRAY = TypeDescriptor("named", name="bytearray")
TEXT_OR_BYTES = make_union(TEXT, BINARY, BYTE_ARRAY)

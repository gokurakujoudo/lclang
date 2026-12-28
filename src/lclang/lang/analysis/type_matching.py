"""Check type relationships and project concrete containers onto generic interfaces.

Defines ``project_arguments``, ``accepts_type``, ``accepts_callback`` and ``matches_literal``.
"""

from lclang.lang.analysis.container_inference import infer_item
from lclang.lang.analysis.member_resolution import expand_literals
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_named
from lclang.lang.types import CallableSignature, TypeDescriptor

# Unitless protocol names reflect the iterable and mapping types in the standard
# catalog. Each interface has a different element projection and set of methods.
SEQUENCES = ("str", "bytes", "bytearray", "range", "tuple", "list", "Sequence")
MAPPINGS = ("dict", "Mapping")
SETS = ("set", "frozenset", "Set")
SIZED = (*SEQUENCES, *MAPPINGS, *SETS)
ITERABLES = (*SIZED, "Iterable", "Iterator", "Generator", "Reversible")
OPEN_KINDS = ("unknown", "typevar", "self")


def project_arguments(
    actual: TypeDescriptor, expected: TypeDescriptor
) -> tuple[TypeDescriptor, ...] | None:
    """Project a supplied type onto the expected generic parameters.

    :param actual: Supplied type with no outer union.
    :param expected: Generic target with known parameters.
    :returns: The corresponding arguments, or None for an incompatible shape.
    """
    name = expected.name
    source = actual.name
    args = tuple(actual.args)
    if actual.kind in ("class", "enum", "namespace"):
        return None
    if name == "tuple" and source == "tuple" and expected.args[-1].name == "Ellipsis":
        return infer_item(actual), make_named("Ellipsis")
    if name == source or (name == "Mapping" and source in MAPPINGS):
        return args or (UNKNOWN,) * len(expected.args)
    if name == "PathLike" and source == "Path":
        return (make_named("str"),)
    if name == "AsyncIterable" and source in ("AsyncIterator", "AsyncGenerator"):
        return (args[0] if args else UNKNOWN,)
    if (
        name == "Iterable"
        and source in ITERABLES
        or name == "Sequence"
        and source in SEQUENCES
        or name == "Set"
        and source in SETS
        or name == "Reversible"
        and source in (*SEQUENCES, "dict")
    ):
        if source in ("Generator", "Set", "Reversible") and args:
            return (args[0],)
        return (infer_item(actual),)
    return None


def matches_literal(value: object, expected: TypeDescriptor) -> bool:
    """Compare a scalar to allowed literal values without equating True and 1.

    :param value: Parsed constant or declared literal.
    :param expected: Set of declared alternatives.
    :returns: Whether one alternative has both the same type and the same value.
    """
    return any(type(v) is type(value) and v == value for v in expected.literals)


def accepts_type(actual: TypeDescriptor, expected: TypeDescriptor) -> bool:
    """Check whether the available static evidence permits assignment.

    :param actual: Supplied type, possibly a union.
    :param expected: Parameter or field type.
    :returns: False only for a known incompatibility.
    """
    if actual == expected or actual.kind in OPEN_KINDS or expected.kind in OPEN_KINDS:
        return True
    if actual.kind == "union":
        return all(accepts_type(a, expected) for a in actual.args)
    if actual.kind == "literal" and len(actual.literals) > 1:
        return all(
            accepts_type(TypeDescriptor("literal", literals=(value,)), expected)
            for value in actual.literals
        )
    if expected.kind == "union":
        return any(accepts_type(actual, e) for e in expected.args)
    if actual.kind == "literal":
        if expected.kind == "literal":
            return all(matches_literal(v, expected) for v in actual.literals)
        return all(accepts_type(a, expected) for a in expand_literals(actual))
    if expected.kind == "instance":
        return actual.kind == "generic" and actual.name == expected.name
    if expected.kind == "named":
        if expected.name == "object":
            return True
        if expected.name == "Sized":
            return actual.name in SIZED
        if expected.name == "float" and actual.name == "int":
            return True
        return actual.kind == "generic" and actual.name == expected.name
    if expected.kind == "generic":
        args = project_arguments(actual, expected)
        return (
            args is not None
            and len(args) == len(expected.args)
            and all(accepts_type(a, b) for a, b in zip(args, expected.args, strict=True))
        )
    if expected.kind == actual.kind == "callable":
        return all(
            any(accepts_callback(a, e) for a in actual.signatures) for e in expected.signatures
        )
    return False


def accepts_callback(actual: CallableSignature, expected: CallableSignature) -> bool:
    """Check positional callback inputs contravariantly and results covariantly.

    :param actual: A supplied callback overload.
    :param expected: A callback signature used by the caller.
    :returns: Whether this overload accepts the required positional call.
    """
    if not accepts_type(actual.return_type, expected.return_type):
        return False
    if any(p.kind.startswith("var_") for p in expected.parameters):
        return True
    count = len(expected.parameters)
    positional = [p for p in actual.parameters if p.kind.startswith("positional")]
    if any(p.required for p in positional[count:]) or any(
        p.kind == "keyword_only" and p.required for p in actual.parameters
    ):
        return False
    rest = next((p for p in actual.parameters if p.kind == "var_positional"), None)
    for index, required in enumerate(expected.parameters):
        offered = positional[index] if index < len(positional) else rest
        if offered is None or not accepts_type(required.type, offered.type):
            return False
    return True

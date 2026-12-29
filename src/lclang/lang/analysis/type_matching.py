"""Match types to interfaces independently of expression syntax and diagnostics.

Defines ``ITEM_PROTOCOLS``, ``project_arguments``, ``accepts_type``, ``match_callback``,
``accepts_callback`` and ``matches_literal``.
"""

from collections.abc import Mapping

from lclang.lang.analysis.container_inference import ASYNC_ITERABLES, infer_item
from lclang.lang.analysis.member_resolution import expand_literals
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_named
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDeclaration, TypeDescriptor
from lclang.lang.types.type_declaration import get_class_lineage

# Unitless protocol names reflect the iterable and mapping types in the standard
# catalog. Each interface has a different element projection and set of methods.
SEQUENCES = ("str", "bytes", "bytearray", "range", "tuple", "list", "Sequence")
MAPPINGS = ("dict", "Mapping")
SETS = ("set", "frozenset", "Set")
SIZED = (*SEQUENCES, *MAPPINGS, *SETS)
ITERABLES = (*SIZED, "Iterable", "Iterator", "Generator", "Reversible")
OPEN_KINDS = ("unknown", "typevar", "self")

# These generic protocols project a single item type from the listed sources.
# Async and synchronous iterators require different Python iteration methods.
ITEM_PROTOCOLS = {
    "Iterable": ITERABLES,
    "Iterator": ("Generator",),
    "AsyncIterable": ASYNC_ITERABLES,
    "AsyncIterator": ("AsyncGenerator",),
    "Sequence": SEQUENCES,
    "Set": SETS,
    "Reversible": (*SEQUENCES, "dict"),
}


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
    if source in ITEM_PROTOCOLS.get(name or "", ()):
        return (infer_item(actual),)
    return None


def matches_literal(value: object, expected: TypeDescriptor) -> bool:
    """Compare a scalar to allowed literal values without equating True and 1.

    :param value: Parsed constant or declared literal.
    :param expected: Set of declared alternatives.
    :returns: Whether one alternative has both the same type and the same value.
    """
    return any(type(v) is type(value) and v == value for v in expected.literals)


def accepts_type(
    actual: TypeDescriptor,
    expected: TypeDescriptor,
    declarations: Mapping[str, TypeDeclaration] | None = None,
) -> bool:
    """Check whether the available static evidence permits assignment.

    :param actual: Supplied type, possibly a union.
    :param expected: Parameter or field type.
    :param declarations: Frozen evidence for nominal inheritance.
    :returns: False only for a known incompatibility.
    """
    if actual == expected or actual.kind in OPEN_KINDS or expected.kind in OPEN_KINDS:
        return True
    if actual.kind == "union":
        return all(accepts_type(a, expected, declarations) for a in actual.args)
    if actual.kind == "literal" and len(actual.literals) > 1:
        return all(
            accepts_type(TypeDescriptor("literal", literals=(value,)), expected)
            for value in actual.literals
        )
    if expected.kind == "union":
        return any(accepts_type(actual, e, declarations) for e in expected.args)
    if actual.kind == "literal":
        if expected.kind == "literal":
            return all(matches_literal(v, expected) for v in actual.literals)
        return all(accepts_type(a, expected) for a in expand_literals(actual))
    if actual.kind == expected.kind and actual.kind in ("instance", "class") and declarations:
        child = declarations.get(str(actual.name))
        parent = declarations.get(str(expected.name))
        if child and parent and (lineage := get_class_lineage(parent)):
            return any(base is lineage[0] for base in get_class_lineage(child)[1:])
        return False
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
            any(accepts_callback(a, e, declarations) for a in actual.signatures)
            for e in expected.signatures
        )
    return False


def match_callback(
    actual: CallableSignature,
    expected: CallableSignature,
    declarations: Mapping[str, TypeDeclaration] | None = None,
) -> tuple[tuple[ParameterSpec, ParameterSpec], ...] | None:
    """Pair compatible callback arguments by position or explicit keyword.

    :param actual: A supplied callback overload.
    :param expected: A callback signature used by the caller.
    :param declarations: Frozen evidence for nominal inheritance.
    :returns: Supplied and expected parameters, or None for an incompatible overload.
    """
    if not accepts_type(actual.return_type, expected.return_type, declarations):
        return None
    # A variadic-only contract describes an unspecified argument list, as in
    # Callable[..., T]. It supplies evidence about the result alone.
    fixed = [p for p in expected.parameters if not p.kind.startswith("var_")]
    if expected.parameters and not fixed:
        return ()
    positional = iter(p for p in actual.parameters if p.kind.startswith("positional"))
    keywords = {
        p.name: p for p in actual.parameters if p.kind in ("positional_or_keyword", "keyword_only")
    }
    rest = next((p for p in actual.parameters if p.kind == "var_positional"), None)
    extra = next((p for p in actual.parameters if p.kind == "var_keyword"), None)
    pairs: list[tuple[ParameterSpec, ParameterSpec]] = []
    used: set[str] = set()
    for wanted in fixed:
        offered = (
            keywords.get(wanted.name, extra)
            if wanted.kind == "keyword_only"
            else next(positional, rest)
        )
        if (
            offered is None
            or offered.name in used
            or offered.required
            and not wanted.required
            or not accepts_type(wanted.type, offered.type, declarations)
        ):
            return None
        if not offered.kind.startswith("var_"):
            used.add(offered.name)
        pairs.append((offered, wanted))
    if any(p.required and p.name not in used for p in actual.parameters):
        return None
    return tuple(pairs)


def accepts_callback(
    actual: CallableSignature,
    expected: CallableSignature,
    declarations: Mapping[str, TypeDeclaration] | None = None,
) -> bool:
    """Check callback inputs contravariantly and results covariantly.

    :param actual: A supplied callback overload.
    :param expected: A signature describing how the callback will be used.
    :param declarations: Frozen evidence for nominal inheritance.
    :returns: Whether the supplied overload accepts that call.
    """
    return match_callback(actual, expected, declarations) is not None

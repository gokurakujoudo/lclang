"""Collect type arguments independently for each candidate signature.

Defines ``specialize_signature``, ``specialize_receiver``, ``collect_arguments``,
``collect_callback_arguments`` and ``get_type_variables``.
"""

from collections.abc import Iterable, Iterator, Mapping

from lclang.lang.analysis.call_results import BoundArgument
from lclang.lang.analysis.member_resolution import substitute_signature
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_union
from lclang.lang.analysis.type_matching import accepts_type, match_callback, project_arguments
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDeclaration, TypeDescriptor
from lclang.lang.types.callable_signature import get_method_binding


def get_type_variables(value: TypeDescriptor) -> Iterator[str]:
    """Find variables recursively without expanding named declarations.

    :param value: Descriptor to inspect.
    :returns: Names of the type variables in this descriptor.
    """
    if value.kind == "typevar":
        yield str(value.name)
    for arg in value.args:
        yield from get_type_variables(arg)
    for signature in value.signatures:
        for parameter in signature.parameters:
            yield from get_type_variables(parameter.type)
        yield from get_type_variables(signature.return_type)


def collect_arguments(
    actual: TypeDescriptor,
    expected: TypeDescriptor,
    mapping: dict[str, TypeDescriptor],
    declarations: Mapping[str, TypeDeclaration] | None = None,
) -> None:
    """Read type variables from containers, callbacks and compatible alternatives.

    :param actual: Supplied argument type.
    :param expected: Parameter type before specialization.
    :param mapping: Candidate-local evidence, updated in place.
    :param declarations: Frozen evidence for nominal inheritance.
    """
    if expected.kind == "typevar":
        name = str(expected.name)
        prior = mapping.get(name)
        mapping[name] = actual if prior is None else make_union((prior, actual))
    elif actual.kind == "union":
        for member in actual.args:
            collect_arguments(member, expected, mapping, declarations)
    elif expected.kind == "union":
        candidates = [
            option for option in expected.args if accepts_type(actual, option, declarations)
        ]
        specific = [option for option in candidates if option.kind != "typevar"]
        for option in specific or candidates:
            collect_arguments(actual, option, mapping, declarations)
    elif expected.kind == "generic":
        args = project_arguments(actual, expected)
        if args is not None:
            for supplied, required in zip(args, expected.args, strict=False):
                collect_arguments(supplied, required, mapping, declarations)
    elif actual.kind == expected.kind == "callable":
        collect_callback_arguments(actual, expected, mapping, declarations)


def collect_callback_arguments(
    actual: TypeDescriptor,
    expected: TypeDescriptor,
    mapping: dict[str, TypeDescriptor],
    declarations: Mapping[str, TypeDeclaration] | None,
) -> None:
    """Collect parameter and return types from each compatible overload pair.

    :param actual: Supplied callback and its overloads.
    :param expected: Callback signatures required at the call site.
    :param mapping: Type arguments collected for the current candidate.
    :param declarations: Class hierarchy used for matching nested callbacks.
    """
    for supplied in actual.signatures:
        for required in expected.signatures:
            pairs = match_callback(supplied, required, declarations)
            if pairs is None:
                continue
            for given, wanted in pairs:
                collect_arguments(given.type, wanted.type, mapping, declarations)
            collect_arguments(supplied.return_type, required.return_type, mapping, declarations)


def specialize_receiver(
    signature: CallableSignature,
    arguments: Iterable[tuple[ParameterSpec | None, TypeDescriptor | None]],
    declarations: Mapping[str, TypeDeclaration] | None = None,
) -> CallableSignature:
    """Fix the class type arguments before other inputs can widen them.

    :param signature: One candidate before call inference.
    :param arguments: Matched parameters and supplied types, in source order.
        Either may be unavailable in an incomplete call.
    :param declarations: Frozen evidence for nominal inheritance.
    :returns: The signature specialized from a known explicit receiver, if present.
    """
    owner = get_method_binding(signature).generic_owner
    if owner is not None:
        for parameter, actual in arguments:
            if (
                parameter is not None
                and parameter.kind.startswith("positional")
                and parameter is signature.parameters[0]
                and actual is not None
            ):
                mapping: dict[str, TypeDescriptor] = {}
                collect_arguments(actual, owner, mapping, declarations)
                return substitute_signature(signature, mapping)
    return signature


def specialize_signature(
    signature: CallableSignature,
    arguments: tuple[BoundArgument, ...],
    declarations: Mapping[str, TypeDeclaration] | None = None,
) -> CallableSignature:
    """Substitute evidence from the current call, leaving no free result variables.

    :param signature: Declaration before argument matching.
    :param arguments: Known argument bindings for this candidate.
    :param declarations: Frozen evidence for nominal inheritance.
    :returns: Detached signature with unknowns for unconstrained variables.
    """
    signature = specialize_receiver(
        signature, ((arg.parameter, arg.actual) for arg in arguments), declarations
    )
    mapping: dict[str, TypeDescriptor] = {}
    for argument in arguments:
        expected = signature.parameters[argument.parameter_index].type
        collect_arguments(argument.actual, expected, mapping, declarations)
    for variable in get_type_variables(signature.return_type):
        mapping.setdefault(variable, UNKNOWN)
    return substitute_signature(signature, mapping)

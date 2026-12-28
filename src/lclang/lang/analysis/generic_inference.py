"""Collect type arguments independently for each candidate signature.

Defines ``specialize_signature``, ``collect_arguments`` and ``get_type_variables``.
"""

from collections.abc import Iterator

from lclang.lang.analysis.call_results import BoundArgument
from lclang.lang.analysis.member_resolution import substitute_signature
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_union
from lclang.lang.analysis.type_matching import accepts_type, match_callback, project_arguments
from lclang.lang.types import CallableSignature, TypeDescriptor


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
    actual: TypeDescriptor, expected: TypeDescriptor, mapping: dict[str, TypeDescriptor]
) -> None:
    """Read type variables from containers, callbacks and compatible alternatives.

    :param actual: Supplied argument type.
    :param expected: Parameter type before specialization.
    :param mapping: Candidate-local evidence, updated in place.
    """
    if expected.kind == "typevar":
        name = str(expected.name)
        prior = mapping.get(name)
        mapping[name] = actual if prior is None else make_union((prior, actual))
    elif actual.kind == "union":
        for member in actual.args:
            collect_arguments(member, expected, mapping)
    elif expected.kind == "union":
        candidates = [option for option in expected.args if accepts_type(actual, option)]
        specific = [option for option in candidates if option.kind != "typevar"]
        for option in specific or candidates:
            collect_arguments(actual, option, mapping)
    elif expected.kind == "generic":
        args = project_arguments(actual, expected)
        if args is not None:
            for supplied, required in zip(args, expected.args, strict=False):
                collect_arguments(supplied, required, mapping)
    elif actual.kind == expected.kind == "callable":
        for supplied_signature in actual.signatures:
            for required_signature in expected.signatures:
                pairs = match_callback(supplied_signature, required_signature)
                if pairs is None:
                    continue
                for given, wanted in pairs:
                    collect_arguments(given.type, wanted.type, mapping)
                collect_arguments(
                    supplied_signature.return_type, required_signature.return_type, mapping
                )


def specialize_signature(
    signature: CallableSignature, arguments: tuple[BoundArgument, ...]
) -> CallableSignature:
    """Substitute evidence from the current call, leaving no free result variables.

    :param signature: Declaration before argument matching.
    :param arguments: Known argument bindings for this candidate.
    :returns: Detached signature with unknowns for unconstrained variables.
    """
    mapping: dict[str, TypeDescriptor] = {}
    for argument in arguments:
        collect_arguments(argument.actual, argument.parameter.type, mapping)
    for variable in get_type_variables(signature.return_type):
        mapping.setdefault(variable, UNKNOWN)
    return substitute_signature(signature, mapping)

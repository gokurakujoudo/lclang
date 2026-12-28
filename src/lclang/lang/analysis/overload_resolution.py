"""Match a parsed call against independent, non-executing signature candidates.

Defines ``Candidate``, ``check_candidate``, ``rank_argument`` and ``resolve_call``.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from lclang.lang.analysis.argument_binding import CallInputs, bind_arguments, expand_arguments
from lclang.lang.analysis.assignability import check_assignment
from lclang.lang.analysis.call_results import BoundArgument, CallIssue, CallResolution, ReadType
from lclang.lang.analysis.generic_inference import get_type_variables, specialize_signature
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_union
from lclang.lang.ast import LclCall
from lclang.lang.types import CallableSignature, TypeDeclaration, TypeDescriptor


@dataclass(frozen=True, slots=True)
class Candidate:
    """Keep the evidence from one attempted overload.

    :param signature: Specialized signature.
    :param arguments: Known value and parameter associations.
    :param issues: Definite errors and policy warnings.
    :param score: Binding errors, mismatches, warnings, type cost and variadic cost.
    """

    signature: CallableSignature
    arguments: tuple[BoundArgument, ...]
    issues: tuple[CallIssue, ...]
    score: tuple[int, int, int, int, int]


def rank_argument(actual: TypeDescriptor, expected: TypeDescriptor) -> int:
    """Prefer literal choices and exact matches to unrestricted parameters.

    :param actual: Argument type.
    :param expected: Original parameter before substitution.
    :returns: Unitless ranking cost. Unknown input cannot disambiguate overloads.
    """
    if actual.kind == "unknown" or expected.kind == "literal":
        return 0
    if actual == expected:
        return 1
    if expected.kind in ("typevar", "unknown") or expected.name == "object":
        return 4
    if next(get_type_variables(expected), None) is not None:
        return 3
    return 2


def check_candidate(
    node: LclCall,
    inputs: CallInputs,
    signature: CallableSignature,
    infer: ReadType,
    declarations: Mapping[str, TypeDeclaration] | None,
    strict_enums: bool,
) -> Candidate:
    """Bind one candidate and retain detailed type mismatches for the nearest failure.

    :param node: Parsed call.
    :param inputs: Expanded arguments shared by all candidates.
    :param signature: One original overload.
    :param infer: Read types of nested values.
    :param declarations: Available enum declarations.
    :param strict_enums: Require enum identity even for published string values.
    :returns: Candidate with specialized types and a comparable score.
    """
    bound, errors = bind_arguments(node, inputs, signature)
    result = specialize_signature(signature, bound)
    arguments: list[BoundArgument] = []
    issues = list(errors)
    cost = 0
    for item in bound:
        parameter = result.parameters[item.parameter_index]
        arguments.append(replace(item, parameter=parameter))
        cost += rank_argument(item.actual, item.parameter.type)
        problems = check_assignment(
            item.value,
            item.actual,
            parameter.type,
            infer,
            declarations=declarations,
            strict_enums=strict_enums,
        )
        issues.extend(replace(problem, parameter_name=parameter.name) for problem in problems)
    warnings = sum(issue.warning for issue in issues)
    # With an open spread we cannot tell if a variadic slot will be needed.
    variadic = sum(
        p.kind == "var_keyword"
        and not inputs.open_keywords
        or p.kind == "var_positional"
        and None not in inputs.positional
        for p in signature.parameters
    )
    score = (len(errors), len(issues) - warnings, warnings, cost, variadic)
    return Candidate(result, tuple(arguments), tuple(issues), score)


def resolve_call(
    node: LclCall,
    signatures: Sequence[CallableSignature],
    infer: ReadType,
    *,
    declarations: Mapping[str, TypeDeclaration] | None = None,
    strict_enums: bool = True,
) -> CallResolution:
    """Choose the most specific overloads and retain the context for signature help.

    :param node: Parsed call, with arguments in source order.
    :param signatures: Declared overloads after member binding.
    :param infer: Read a cached static expression type.
    :param declarations: Types containing any explicitly published enum values.
    :param strict_enums: Reject string aliases unless explicitly disabled.
    :returns: Matching overload indices, argument context, result and diagnostics.
    """
    if not signatures:
        return CallResolution(
            UNKNOWN, (), (), None, (), (CallIssue("not_callable", node.function),)
        )
    inputs = expand_arguments(node, infer)
    candidates = tuple(
        check_candidate(node, inputs, signature, infer, declarations, strict_enums)
        for signature in signatures
    )
    shapes = tuple(c.signature for c in candidates)
    best = min(candidates, key=lambda c: c.score)
    if best.score[1]:
        issues = best.issues
        if len(candidates) > 1:
            failure = next(issue for issue in issues if not issue.warning)
            issues = (replace(failure, kind="no_matching_overload"),)
        return CallResolution(UNKNOWN, shapes, (), None, best.arguments, issues)
    matched = tuple(i for i, c in enumerate(candidates) if c.score == best.score)
    active = matched[0] if len(matched) == 1 else None
    result = make_union(shapes[i].return_type for i in matched)
    return CallResolution(result, shapes, matched, active, best.arguments, best.issues)

"""Match a parsed call against independent, non-executing signature candidates.

Defines ``Candidate``, ``check_candidate``, ``rank_argument``, ``resolve_call``,
``select_overload``, ``expand_choices`` and ``combine_choices``.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import product
from math import prod

from lclang.lang.analysis.argument_binding import CallInputs, bind_arguments, expand_arguments
from lclang.lang.analysis.assignability import check_assignment
from lclang.lang.analysis.call_results import BoundArgument, CallIssue, CallResolution, ReadType
from lclang.lang.analysis.generic_inference import get_type_variables, specialize_signature
from lclang.lang.analysis.type_compatibility import UNKNOWN, get_alternatives, make_union
from lclang.lang.ast import LclCall, LclFunction
from lclang.lang.stdlib.builtin_signatures import SYNCHRONOUS_CALLBACK
from lclang.lang.types import CallableSignature, TypeDeclaration, TypeDescriptor

# Count candidate input combinations, not overloads. Six independent binary
# choices cover common optional arguments while bounding exponential searches.
MAX_INPUT_CHOICES = 64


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
    :param declarations: Published class relationships and enum values.
    :param strict_enums: Require enum identity even for published string values.
    :returns: Candidate with specialized types and a comparable score.
    """
    bound, errors = bind_arguments(node, inputs, signature)
    result = specialize_signature(signature, bound, declarations)
    arguments: list[BoundArgument] = []
    issues = list(errors)
    cost = 0
    for item in bound:
        parameter = result.parameters[item.parameter_index]
        arguments.append(replace(item, parameter=parameter))
        cost += rank_argument(item.actual, item.parameter.type)
        if item.parameter.type is SYNCHRONOUS_CALLBACK and isinstance(item.value, LclFunction):
            issues.append(
                CallIssue(
                    "argument_type_mismatch",
                    item.value,
                    parameter.name,
                    SYNCHRONOUS_CALLBACK,
                    item.actual,
                )
            )
            continue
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
    :param declarations: Published class relationships and enum values.
    :param strict_enums: Reject string aliases unless explicitly disabled.
    :returns: Matching overload indices, argument context, result and diagnostics.
    """
    if not signatures:
        return CallResolution(
            UNKNOWN, (), (), None, (), (CallIssue("not_callable", node.function),)
        )
    inputs = expand_arguments(node, infer)
    overall = select_overload(node, inputs, signatures, infer, declarations, strict_enums)
    if len(signatures) == 1 or inputs.issues:
        return overall
    choices = expand_choices(inputs)
    if not choices:
        return overall
    selected = tuple(
        select_overload(node, branch, signatures, infer, declarations, strict_enums)
        for branch in choices
    )
    return combine_choices(overall, selected)


def select_overload(
    node: LclCall,
    inputs: CallInputs,
    signatures: Sequence[CallableSignature],
    infer: ReadType,
    declarations: Mapping[str, TypeDeclaration] | None,
    strict_enums: bool,
) -> CallResolution:
    """Compare the scores for one supplied combination of argument types.

    :param node: Parsed call.
    :param inputs: One combination of argument types.
    :param signatures: Available overloads in declaration order.
    :param infer: Type reader for nested displays.
    :param declarations: Published host types.
    :param strict_enums: Whether matching enum strings must be rejected.
    :returns: Best candidates, specialized signatures and binding failures.
    """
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


def expand_choices(inputs: CallInputs) -> list[CallInputs]:
    """Split union arguments when the cartesian product fits the search budget.

    :param inputs: Expanded arguments before signature binding.
    :returns: Individual combinations or an empty list to retain the original result.
    """
    values = [v for v in inputs.positional if v is not None] + inputs.keywords
    options = [
        tuple(
            part
            for t in get_alternatives(v.actual)
            for part in (
                tuple(TypeDescriptor("literal", literals=(literal,)) for literal in t.literals)
                if t.kind == "literal"
                else (t,)
            )
        )
        for v in values
    ]
    if not 1 < prod(len(o) for o in options) <= MAX_INPUT_CHOICES:
        return []
    choices: list[CallInputs] = []
    for combination in product(*options):
        types = iter(combination)
        choices.append(
            replace(
                inputs,
                positional=[
                    replace(v, actual=next(types)) if v else None for v in inputs.positional
                ],
                keywords=[replace(v, actual=next(types)) for v in inputs.keywords],
            )
        )
    return choices


def combine_choices(overall: CallResolution, results: tuple[CallResolution, ...]) -> CallResolution:
    """Accept a union only when all alternatives match a declared overload.

    :param overall: Baseline signatures with the unsplit argument types.
    :param results: Per-combination overload matches.
    :returns: Combined return and parameter types, or the first incompatible combination.
    """
    for result in results:
        if not result.matched_indices:
            return result
    matches = tuple(sorted({i for result in results for i in result.matched_indices}))
    arguments: list[BoundArgument] = []
    for item in results[0].arguments:
        expected = make_union(
            arg.parameter.type
            for result in results
            for arg in result.arguments
            if arg.argument_index == item.argument_index and arg.value is item.value
        )
        arguments.append(replace(item, parameter=replace(item.parameter, type=expected)))
    return replace(
        overall,
        return_type=make_union(r.return_type for r in results),
        arguments=tuple(arguments),
        matched_indices=matches,
        active_signature=matches[0] if len(matches) == 1 else None,
        issues=next((r.issues for r in results if r.issues), ()),
    )

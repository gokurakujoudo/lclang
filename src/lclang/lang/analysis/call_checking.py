"""Call diagnostics and return types for declared functions, methods and operators.

Defines ``infer_call``, ``infer_environment_lookup``, ``check_receiver``, ``report_issue`` and
``infer_host_operation``.
"""

from dataclasses import replace

from lclang.error import LanguageErrorCode
from lclang.lang.analysis.call_results import CallIssue, CallResolution
from lclang.lang.analysis.container_inference import ASYNC_ITERABLES
from lclang.lang.analysis.inference_state import InferenceState, describe_type
from lclang.lang.analysis.member_resolution import resolve_member
from lclang.lang.analysis.overload_resolution import resolve_call
from lclang.lang.analysis.type_compatibility import UNKNOWN, get_alternatives, make_union
from lclang.lang.ast import (
    LclAstNode,
    LclAttribute,
    LclBinary,
    LclCall,
    LclConstant,
    LclPositionalArgument,
    LclSafeAttribute,
    LclUnary,
)
from lclang.lang.stdlib.builtin_signatures import SYNCHRONOUS_CALLBACK
from lclang.lang.types import CallableSignature, TypeDescriptor

# Unitless issue tags are emitted by binding and overload matching. Keep their
# codes independent of the wording in the diagnostic.
CALL_ISSUES = {
    "not_callable": (LanguageErrorCode.E52_NOT_CALLABLE, "The target is not callable."),
    "argument_type_mismatch": (
        LanguageErrorCode.E52_ARGUMENT_TYPE_MISMATCH,
        "Incompatible argument type.",
    ),
    "no_matching_overload": (
        LanguageErrorCode.E52_NO_MATCHING_OVERLOAD,
        "No overload accepts these arguments.",
    ),
    "missing_argument": (LanguageErrorCode.E52_MISSING_ARGUMENT, "A required argument is missing."),
    "argument_binding_conflict": (
        LanguageErrorCode.E52_ARGUMENT_BINDING_CONFLICT,
        "Conflicting argument bindings.",
    ),
    "unexpected_argument": (LanguageErrorCode.E52_UNEXPECTED_ARGUMENT, "Unexpected argument."),
}


def report_issue(state: InferenceState, issue: CallIssue) -> None:
    """Report the closest failing expression, such as a single list item.

    :param state: Current document and diagnostic sink.
    :param issue: Binding or assignment problem selected by the overload search.
    """
    code, message = CALL_ISSUES[issue.kind]
    if issue.parameter_name is not None:
        message += f" Parameter '{issue.parameter_name}'."
    if issue.expected is SYNCHRONOUS_CALLBACK:
        message += " This built-in requires a synchronous callback. Use a comprehension instead."
    elif issue.expected is not None and issue.actual is not None:
        if issue.actual.name in ASYNC_ITERABLES and issue.expected.name == "Iterable":
            message += (
                f" Expected a synchronous iterable, received {describe_type(issue.actual)}."
                " Use iter.collect(...) to supply a list."
            )
        else:
            message += (
                f" Expected {describe_type(issue.expected)},"
                f" received {describe_type(issue.actual)}."
            )
    state.report(
        code,
        issue.node.span,
        message,
        severity="warning" if issue.warning else "error",
        expected=issue.expected,
        actual=issue.actual,
    )


def infer_environment_lookup(
    state: InferenceState, node: LclCall, resolution: CallResolution
) -> TypeDescriptor:
    """Apply scoped environment overrides without reading process variables.

    :param state: Current lexical bindings and inferred types.
    :param node: Original environment lookup.
    :param resolution: Bound name and optional default.
    :returns: The visible override, a normal lookup type or unknown for a dynamic override.
    """
    label = next((arg.value for arg in resolution.arguments if arg.parameter.name == "name"), None)
    if isinstance(label, LclConstant) and type(label.value) is str:
        selected = state.scope.bindings.get(f"env.{label.value}")
        if selected is not None:
            return state.symbols[selected.symbol_id].type
    elif any(name.startswith("env.") for name in state.scope.bindings):
        return UNKNOWN
    return resolution.return_type


def check_receiver(
    state: InferenceState,
    target: TypeDescriptor,
    index: int,
    name: str,
    value: LclAstNode,
    actual: TypeDescriptor,
) -> CallIssue | None:
    """Check a required member when no unique receiver type could be inferred.

    :param state: Constraints retained by the arrow solver.
    :param target: The callable descriptor of this arrow occurrence.
    :param index: Position in the declared parameter list.
    :param name: Parameter name for the diagnostic.
    :param value: Supplied argument or default expression.
    :param actual: Observed type without evaluating the expression.
    :returns: A mismatch only for a known incompatible receiver.
    """
    evidence = state.receiver_checks.get((id(target), index))
    if evidence and not evidence.supports_members(actual):
        return CallIssue("argument_type_mismatch", value, name, actual=actual)
    return None


def infer_call(state: InferenceState, node: LclCall) -> TypeDescriptor:
    """Bind one call and record evidence for editor queries.

    :param state: Completed types of callee and arguments.
    :param node: Parsed call occurrence.
    :returns: Specialized result without invoking the function.
    """
    callee = node.function
    callable_type = state.read(callee)
    targets = get_alternatives(callable_type)
    if any(t.kind in ("unknown", "typevar", "self", "class", "instance") for t in targets):
        return UNKNOWN
    # Each possible function must accept the call. Its overloads, in
    # contrast, offer alternative ways to bind that same function.
    results = tuple(
        resolve_call(
            node,
            target.signatures,
            state.read,
            declarations=state.declarations,
            strict_enums=state.options.strict_enums,
        )
        for target in targets
    )
    resolution = next((r for r in results if not r.matched_indices), results[0])
    if len(results) > 1 and resolution.matched_indices:
        indices: list[int] = []
        signatures: list[CallableSignature] = []
        for result in results:
            indices.extend(len(signatures) + i for i in result.matched_indices)
            signatures.extend(result.signatures)
        resolution = replace(
            resolution,
            return_type=make_union(r.return_type for r in results),
            signatures=tuple(signatures),
            matched_indices=tuple(indices),
            active_signature=None,
            issues=next((r.issues for r in results if r.issues), ()),
        )
    missing: list[CallIssue] = []
    for arg in resolution.arguments:
        problem = check_receiver(
            state, callable_type, arg.parameter_index, arg.parameter.name, arg.value, arg.actual
        )
        if problem:
            missing.append(problem)
    if missing:
        resolution = replace(
            resolution,
            return_type=UNKNOWN,
            matched_indices=(),
            active_signature=None,
            issues=(*resolution.issues, *missing),
        )
    for issue in resolution.issues:
        report_issue(state, issue)
    if (
        isinstance(callee, (LclAttribute, LclSafeAttribute))
        and callee.name == "get"
        and state.read(callee.value).name == "Environment"
        and resolution.matched_indices
    ):
        resolution = replace(
            resolution, return_type=infer_environment_lookup(state, node, resolution)
        )
    state.calls[id(node)] = resolution
    for argument in resolution.arguments:
        state.expected_types[id(argument.value)] = argument.parameter.type
    return resolution.return_type


def infer_host_operation(
    state: InferenceState,
    node: LclBinary | LclUnary,
    receiver: TypeDescriptor,
    operand: TypeDescriptor | None = None,
) -> TypeDescriptor | None:
    """Use bound operator signatures without calling a Python data model method.

    :param state: Catalog and inferred operand types.
    :param node: Original unary or binary operation.
    :param receiver: Left-hand or sole operand type.
    :param operand: Right-hand type for the current union alternative.
    :returns: None for an incompatible signature, unknown when no declaration is available.
    """
    target, member = resolve_member(receiver, node.operator.value, state.declarations)
    if member is None or member.kind != "operator" or target is None or not target.signatures:
        return UNKNOWN
    if isinstance(node, LclBinary):
        argument = LclPositionalArgument(node.right, span=node.right.span)
        call = LclCall(node.left, (argument,), span=node.span)
    else:
        call = LclCall(node.operand, span=node.span)
    resolution = resolve_call(
        call,
        target.signatures,
        lambda value: (
            operand
            if operand is not None and isinstance(node, LclBinary) and value is node.right
            else state.read(value)
        ),
        declarations=state.declarations,
        strict_enums=state.options.strict_enums,
    )
    if not resolution.matched_indices:
        return None
    for issue in resolution.issues:
        report_issue(state, issue)
    return resolution.return_type

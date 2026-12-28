"""Build call signatures and local parameter types for LCL arrow functions.

Defines ``PARAMETER_MODES``, ``make_parameter``, ``get_local_type``,
``get_projection`` and ``infer_signature``.
"""

from collections.abc import Mapping
from dataclasses import replace

from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_generic, make_named
from lclang.lang.ast import LclAstNode, LclFunction, LclList, LclName, LclParameter, ParameterKind
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor

# Unitless tags translate the four grammar modes to the shared host signature
# vocabulary. LCL's ordinary parameters accept both positional and keyword calls.
PARAMETER_MODES = {
    ParameterKind.POSITIONAL: "positional_or_keyword",
    ParameterKind.KEYWORD_ONLY: "keyword_only",
    ParameterKind.VAR_POSITIONAL: "var_positional",
    ParameterKind.VAR_KEYWORD: "var_keyword",
}


def make_parameter(node: LclParameter, value: TypeDescriptor = UNKNOWN) -> ParameterSpec:
    """Describe the argument accepted at a call site without reading a default.

    :param node: Arrow parameter declaration.
    :param value: Expected type of one argument.
    :returns: Signature parameter with the original binding rules.
    """
    return ParameterSpec(
        str(node.name), value, kind=PARAMETER_MODES[node.kind], required=node.default is None
    )


def get_local_type(node: LclParameter, value: TypeDescriptor) -> TypeDescriptor:
    """Model how the evaluator packs variadic arguments in a function body.

    :param node: Parameter declaration.
    :param value: Observed or required type of one argument.
    :returns: Value visible through references to this local parameter.
    """
    if node.kind is ParameterKind.VAR_POSITIONAL:
        return make_generic("tuple", value, make_named("Ellipsis"))
    if node.kind is ParameterKind.VAR_KEYWORD:
        return make_generic("dict", make_named("str"), value)
    return value


def get_projection(body: LclAstNode) -> LclName | None:
    """Recognize an unconstrained identity or singleton list projection.

    :param body: Arrow expression body.
    :returns: A potentially forwarded parameter occurrence.
    """
    if isinstance(body, LclList) and len(body.elements) == 1:
        body = body.elements[0]
    return body if isinstance(body, LclName) else None


def infer_signature(
    state: InferenceState,
    function: LclFunction,
    inputs: Mapping[int, TypeDescriptor],
) -> TypeDescriptor:
    """Keep the relationship between an input and a directly forwarded result.

    :param state: Current estimates for body expressions and lexical bindings.
    :param function: Function declaration.
    :param inputs: Types of supplied arguments keyed by parameter identity.
    :returns: Callable whose type variables can be specialized at each call.
    """
    parameters = [make_parameter(p, inputs.get(id(p), UNKNOWN)) for p in function.parameters]
    result = state.read(function.body)
    projection = get_projection(function.body)
    if projection is not None:
        binding = state.scope.resolve_node(projection)
        for index, parameter in enumerate(function.parameters):
            if (
                parameter.kind in (ParameterKind.POSITIONAL, ParameterKind.KEYWORD_ONLY)
                and parameter.default is None
                and state.scope.resolve_node(parameter) == binding
                and parameters[index].type.kind in ("unknown", "union")
            ):
                variable = TypeDescriptor("typevar", name=f"T{index}")
                parameters[index] = replace(parameters[index], type=variable)
                result = (
                    make_generic("list", variable)
                    if isinstance(function.body, LclList)
                    else variable
                )
    return TypeDescriptor("callable", signatures=(CallableSignature(parameters, result),))

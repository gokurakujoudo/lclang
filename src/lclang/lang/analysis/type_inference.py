"""Infer structural expression types from lexical bindings and host declarations.

Defines ``visit_order``, ``infer_expression``, ``infer_node``, ``infer_coalescing``,
``infer_operation``.
"""

from collections.abc import Iterator

from lclang.error import LanguageErrorCode
from lclang.lang.analysis.access_inference import infer_access
from lclang.lang.analysis.arrow_signatures import check_defaults
from lclang.lang.analysis.call_checking import infer_call, infer_host_operation
from lclang.lang.analysis.container_inference import infer_dictionary, infer_item, infer_sequence
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.member_resolution import expand_literals
from lclang.lang.analysis.operator_inference import infer_binary, infer_unary
from lclang.lang.analysis.type_compatibility import (
    NONE,
    UNKNOWN,
    get_alternatives,
    make_generic,
    make_named,
    make_union,
)
from lclang.lang.ast import (
    LclAssert,
    LclAstNode,
    LclAttribute,
    LclBinary,
    LclBoolean,
    LclCall,
    LclCoalesce,
    LclCompare,
    LclComprehensionClause,
    LclConditional,
    LclConstant,
    LclDict,
    LclDictComprehension,
    LclFunction,
    LclGenerator,
    LclJoinedString,
    LclList,
    LclListComprehension,
    LclName,
    LclRaise,
    LclRecordDisplay,
    LclSafeAttribute,
    LclSet,
    LclSetComprehension,
    LclSlice,
    LclSubscript,
    LclTry,
    LclTuple,
    LclUnary,
    LclWith,
)
from lclang.lang.types import TypeDescriptor


def visit_order(root: LclAstNode) -> Iterator[LclAstNode]:
    """Visit children before parents and comprehension bindings before their uses.

    :param root: Complete expression or a strictly parsed fragment.
    :returns: Nodes in inference order.
    """
    stack = [(root, False)]
    while stack:
        node, ready = stack.pop()
        if ready:
            yield node
            continue
        if isinstance(node, LclComprehensionClause):
            # Bind the target after the iterable and before evaluating the filters.
            stack.extend((condition, False) for condition in reversed(node.conditions))
            stack.append((node, True))
            stack.append((node.iterable, False))
            continue
        stack.append((node, True))
        children: tuple[LclAstNode, ...]
        if isinstance(
            node, (LclListComprehension, LclSetComprehension, LclGenerator, LclDictComprehension)
        ):
            body = node.entry if isinstance(node, LclDictComprehension) else node.element
            children = (*node.clauses, body)
        else:
            children = node.children()
        stack.extend((child, False) for child in reversed(children))


def infer_expression(state: InferenceState, node: LclAstNode) -> TypeDescriptor:
    """Compute evidence for an expression using only existing declarations.

    :param state: Isolated per-analysis state.
    :param node: Strictly parsed root or recovered fragment.
    :returns: Root expression type.
    """
    for current in visit_order(node):
        if isinstance(current, LclComprehensionClause):
            symbol = state.scope.node_symbols[id(current.target)]
            item = infer_item(state.read(current.iterable))
            state.set_binding(symbol, item)
            state.record(current.target, item)
            continue
        value = infer_node(state, current)
        if value is not None:
            state.record(current, value)
    result = state.read(node)
    if result == UNKNOWN and state.options.report_unknown_types:
        state.report(
            LanguageErrorCode.E54_UNKNOWN_TYPE,
            node.span,
            "The available type information is incomplete.",
            severity="information",
        )
    return result


def infer_node(state: InferenceState, node: LclAstNode) -> TypeDescriptor | None:
    """Distinguish expression occurrences from argument and syntax wrappers.

    :param state: Inference evidence for the children.
    :param node: Original syntax node.
    :returns: Expression type, or None for a non-expression wrapper.
    """
    read = state.read
    if isinstance(node, LclConstant):
        return NONE if node.value is None else make_named(type(node.value).__name__)
    if isinstance(node, LclJoinedString):
        return make_named("str")
    if isinstance(node, (LclName, LclAttribute, LclSafeAttribute, LclSubscript)):
        return infer_access(state, node)
    if isinstance(node, (LclList, LclSet, LclTuple)):
        return infer_sequence(node, read)
    if isinstance(node, (LclDict, LclDictComprehension)):
        return infer_dictionary(node, read)
    if isinstance(node, LclRecordDisplay):
        if not state.masked:
            state.records.define_fields(node, state.document_id, read, state.symbols)
        return make_named("LclRecord")
    if isinstance(node, (LclListComprehension, LclSetComprehension, LclGenerator)):
        kind = (
            "list"
            if isinstance(node, LclListComprehension)
            else ("set" if isinstance(node, LclSetComprehension) else "AsyncIterator")
        )
        return make_generic(kind, read(node.element))
    if isinstance(node, LclCompare):
        return make_named("bool")
    if isinstance(node, LclBoolean):
        state.records.combine(node, node.values, read)
        return make_union(map(read, node.values))
    if isinstance(node, LclCoalesce):
        sources = (
            (node.left, node.right) if NONE in get_alternatives(read(node.left)) else (node.left,)
        )
        state.records.combine(node, sources, read)
        return infer_coalescing(read(node.left), read(node.right))
    if isinstance(node, LclConditional):
        state.records.combine(node, (node.when_true, node.when_false), read)
        return make_union((read(node.when_true), read(node.when_false)))
    if isinstance(node, (LclUnary, LclBinary)):
        return infer_operation(state, node)
    if isinstance(node, LclAssert):
        state.records.combine(node, (node.condition,), read)
        return read(node.condition)
    if isinstance(node, LclWith):
        state.records.combine(node, (node.body,), read)
        return read(node.body)
    if isinstance(node, LclTry):
        outcomes = (node.body, *(handler.body for handler in node.handlers))
        state.records.combine(node, outcomes, read)
        return make_union(map(read, outcomes))
    if isinstance(node, LclFunction):
        check_defaults(state, node)
        return read(node)
    if isinstance(node, LclCall):
        return infer_call(state, node)
    if isinstance(node, (LclRaise, LclSlice)):
        return UNKNOWN
    return None


def infer_coalescing(left: TypeDescriptor, right: TypeDescriptor) -> TypeDescriptor:
    """Replace only the null branch of a coalescing expression.

    :param left: First operand.
    :param right: Fallback when the first operand is None.
    :returns: Non-null alternatives and the reachable fallback.
    """
    results: list[TypeDescriptor] = []
    for option in get_alternatives(left):
        if option.kind == "literal" and None in option.literals:
            remaining = tuple(v for v in option.literals if v is not None)
            if remaining:
                results.append(TypeDescriptor("literal", literals=remaining))
            results.append(right)
        else:
            results.append(right if option == NONE else option)
    return make_union(results)


def infer_operation(state: InferenceState, node: LclBinary | LclUnary) -> TypeDescriptor:
    """Combine the results for the possible operand pairs.

    :param state: Previously computed operands.
    :param node: Unary or binary operation.
    :returns: The inferred result or unknown for a rejected operation.
    """
    results: list[TypeDescriptor | None] = []
    if isinstance(node, LclUnary):
        for item in expand_literals(state.read(node.operand)):
            result = infer_unary(node, item)
            if result == UNKNOWN:
                result = infer_host_operation(state, node, item)
            results.append(result)
    else:
        for left in expand_literals(state.read(node.left)):
            for right in expand_literals(state.read(node.right)):
                result = infer_binary(node, left, right)
                if result == UNKNOWN:
                    result = infer_host_operation(state, node, left, right)
                results.append(result)
    if None in results:
        state.report(
            LanguageErrorCode.E53_UNSUPPORTED_OPERANDS,
            node.span,
            f"Unsupported operand types for '{node.operator}'.",
        )
        return UNKNOWN
    return make_union(item for item in results if item is not None)

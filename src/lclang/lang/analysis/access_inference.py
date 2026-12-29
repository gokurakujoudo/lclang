"""Name, member and subscription lookup on lexical and declared types.

Defines ``infer_access``, ``infer_member``, ``infer_subscription``.
"""

from dataclasses import replace

from lclang.error import LanguageErrorCode
from lclang.lang.analysis.container_inference import infer_index
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.member_resolution import expand_literals, resolve_member
from lclang.lang.analysis.operator_inference import SEQUENCES, get_builtin_name
from lclang.lang.analysis.symbols import Reference, Symbol
from lclang.lang.analysis.type_compatibility import NONE, UNKNOWN, make_union
from lclang.lang.ast import (
    LclAttribute,
    LclName,
    LclRecordDisplay,
    LclSafeAttribute,
    LclSlice,
    LclSubscript,
    LclTuple,
)
from lclang.lang.common.source_location import merge_source_spans
from lclang.lang.types import MemberSpec, TypeDescriptor


def infer_access(
    state: InferenceState, node: LclName | LclAttribute | LclSafeAttribute | LclSubscript
) -> TypeDescriptor:
    """Prefer a binding resolved by lexical rules to structural member lookup.

    :param state: Current document and inferred evidence.
    :param node: Name or access to resolve.
    :returns: Binding type or result of member or index lookup.
    """
    if id(node) in state.deferred_accesses:
        return UNKNOWN
    symbol = state.scope.resolve_node(node)
    if symbol is not None:
        if symbol.symbol_id in state.records.bindings:
            state.records.follow(node, (symbol,))
        return state.symbols[symbol.symbol_id].type
    if isinstance(node, LclSubscript) and state.scope.get_reference(node) is None:
        return infer_subscription(state, node)
    ref = state.scope.node_references[id(node)]
    if isinstance(node, LclSafeAttribute) and ref.kind == "path":
        return NONE
    if isinstance(node, (LclName, LclSubscript)) or ref.kind == "path":
        state.report(
            LanguageErrorCode.E51_UNKNOWN_SYMBOL,
            ref.span,
            f"No visible declaration for '{ref.name}'.",
        )
        return UNKNOWN
    return infer_member(state, node, ref)


def infer_member(
    state: InferenceState, node: LclAttribute | LclSafeAttribute, ref: Reference
) -> TypeDescriptor:
    """Resolve each possible receiver without invoking a property or descriptor.

    :param state: Current analysis pass.
    :param node: Normal or null-safe member access.
    :param ref: Physical member name.
    :returns: Combined result of known alternatives.
    """
    fields = state.records.expressions.get(id(node.value))
    if state.masked and isinstance(node.value, LclRecordDisplay):
        # Check a private display in place without publishing its field symbols.
        for field in node.value.fields:
            if field.name == node.name:
                return state.read(field.value)
        fields = dict[str, tuple[Symbol, ...]]()
    values: list[TypeDescriptor] = []
    members: dict[str, MemberSpec] = {}
    for receiver in expand_literals(state.read(node.value)):
        if receiver == NONE and isinstance(node, LclSafeAttribute):
            values.append(NONE)
            continue
        if fields is not None and receiver.name == "LclRecord":
            options = fields.get(node.name)
            if options is None:
                state.report(
                    LanguageErrorCode.E51_UNKNOWN_MEMBER,
                    ref.span,
                    f"The record has no field '{ref.name}'.",
                    actual=receiver,
                )
                return UNKNOWN
            if len(options) == 1:
                state.references[id(node)] = replace(ref, symbol_id=options[0].symbol_id)
            state.records.follow(node, options)
            values.extend(field.type for field in options)
            continue
        result, member = resolve_member(receiver, ref.name, state.declarations)
        if result is None:
            state.report(
                LanguageErrorCode.E51_UNKNOWN_MEMBER,
                ref.span,
                f"The receiver has no member '{ref.name}'.",
                actual=receiver,
            )
            return UNKNOWN
        if member is not None:
            members[str(receiver.name)] = member
        values.append(result)
    if len(members) == 1 and UNKNOWN not in values:
        owner, spec = next(iter(members.items()))
        state.record_member(node, ref, owner, spec)
    return make_union(values)


def infer_subscription(state: InferenceState, node: LclSubscript) -> TypeDescriptor:
    """Check all known container and index alternatives.

    :param state: Current analysis pass.
    :param node: Subscription with the original bracketed index.
    :returns: Item type, slice type or unknown after a diagnostic.
    """
    key = state.read(node.index)
    results: list[TypeDescriptor] = []
    for value in expand_literals(state.read(node.value)):
        if isinstance(node.index, LclSlice) and value.name in (*SEQUENCES, "range", "Sequence"):
            for bound in node.index.children():
                for item in expand_literals(state.read(bound)):
                    if get_builtin_name(item) not in ("", "None", "bool", "int"):
                        state.report(
                            LanguageErrorCode.E53_INVALID_INDEX_TYPE,
                            bound.span,
                            "This slice bound is incompatible with the sequence.",
                            actual=item,
                        )
                        return UNKNOWN
        for option in expand_literals(key):
            inferred = infer_index(value, option, node.index)
            if inferred is None:
                span = node.index.span
                if isinstance(node.index, LclTuple) and node.index.elements:
                    items = node.index.elements
                    span = merge_source_spans(items[0].span, items[-1].span)
                state.report(
                    LanguageErrorCode.E53_INVALID_INDEX_TYPE,
                    span,
                    "This index is incompatible with the receiver.",
                    actual=option,
                )
                return UNKNOWN
            results.append(inferred)
    return make_union(results)

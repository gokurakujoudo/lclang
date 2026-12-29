"""Evaluation for tuple, list, set, record and dictionary displays.

Defines ``evaluate_display``, ``collect_display_items``, ``evaluate_dictionary_display``,
``store_item`` and ``merge_mapping``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from lclang.error import LanguageErrorCode, LclEvaluationError
from lclang.lang.ast import (
    LclAstNode,
    LclDict,
    LclDictUnpack,
    LclGenerator,
    LclKeyValue,
    LclList,
    LclRecordDisplay,
    LclSet,
    LclStarred,
    LclTuple,
)
from lclang.lang.common.lcl_record import LclRecord
from lclang.lang.engine.evaluator.evaluation_budget import check_collection_size
from lclang.lang.engine.evaluator.evaluation_callback import EvaluateNode
from lclang.lang.engine.evaluator.name_resolver import Resolver
from lclang.lang.engine.evaluator.value_iteration import iterate_values, manage_iteration

type DisplayNode = LclTuple | LclList | LclSet | LclDict | LclRecordDisplay


async def evaluate_display(
    node: DisplayNode,
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> object:
    """Evaluate a tuple, list, set, record or dictionary display.

    :param node: Collection-display AST node to evaluate.
    :param resolver: Resolver providing values for nested expressions.
    :param evaluate: Recursive evaluator for display elements and entries.
    :returns: Materialized tuple, list, set, record or dictionary value.

    .. note::
       Starred sequence elements and dictionary unpacking are expanded during
       the same left-to-right traversal used for ordinary elements.
    """
    if isinstance(node, LclDict):
        return await evaluate_dictionary_display(node, resolver, evaluate)
    if isinstance(node, LclRecordDisplay):
        fields: dict[str, object] = {}
        for index, field in enumerate(node.fields, 1):
            fields[str(field.name)] = await evaluate(field.value, resolver)
            check_collection_size(index, field.span)
        return LclRecord(fields)
    return await collect_display_items(node, resolver, evaluate)


def store_item(result: list[object] | set[object], item: object, source: LclAstNode) -> None:
    """Count the resulting items, so duplicate set members cost no extra space.

    :param result: List or set under construction.
    :param item: Evaluated item from a display or comprehension.
    :param source: Expression responsible for this write.
    :raises LclEvaluationError: If the result exceeds the collection limit.
    """
    if isinstance(result, list):
        result.append(item)
    else:
        result.add(item)
    check_collection_size(len(result), source.span)


async def merge_mapping(
    result: dict[object, object], mapping: Mapping[object, object], source: LclDictUnpack
) -> None:
    """Read one key and value at a time, counting distinct keys after each write.

    :param result: Dictionary under construction.
    :param mapping: Validated operand of a double-star expansion.
    :param source: Source of the unpacking operation.
    :raises LclEvaluationError: If adding a new key exceeds the collection limit.
    """
    keys = iter(mapping)
    async with manage_iteration(keys, borrowed_from=mapping):
        while True:
            try:
                key = next(keys)
            except StopIteration:
                return
            result[key] = mapping[key]
            check_collection_size(len(result), source.span)


async def collect_display_items(
    node: LclList | LclTuple | LclSet,
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> list[object] | tuple[object, ...] | set[object]:
    """Collect display items in source order, including starred expansions.

    :param node: List, tuple or set display.
    :param resolver: Scope used to resolve the elements.
    :param evaluate: Recursive evaluator for each element expression.
    :returns: A list, tuple or set matching the display.
    :raises LclEvaluationError: If expansion fails or the collection exceeds its limit.
    """
    result: list[object] | set[object] = set() if isinstance(node, LclSet) else []
    for element in node.elements:
        if isinstance(element, LclStarred):
            expanded = await evaluate(element.value, resolver)
            items = iterate_values(expanded, owned=isinstance(element.value, LclGenerator))
            async with manage_iteration(items):
                async for item in items:
                    store_item(result, item, element)
        else:
            store_item(result, await evaluate(element, resolver), element)
    return tuple(result) if isinstance(node, LclTuple) else result


async def evaluate_dictionary_display(
    node: LclDict,
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> dict[object, object]:
    """Evaluate dictionary entries and merge unpacked mappings.

    :param node: Dictionary-display AST node containing key-value entries.
    :param resolver: Resolver providing values for keys, values, and unpacking.
    :param evaluate: Recursive evaluator for dictionary entry expressions.
    :returns: Materialized dictionary assembled in source order.
    :raises LclEvaluationError: If an entry has an unsupported AST type or a
       dictionary-unpacking value is not a mapping, or the result exceeds its limit.

    .. note::
       Later entries replace earlier values for duplicate keys, matching normal
       dictionary update semantics.
    """
    result: dict[object, object] = {}
    for entry in node.entries:
        if isinstance(entry, LclKeyValue):
            key = await evaluate(entry.key, resolver)
            result[key] = await evaluate(entry.value, resolver)
            check_collection_size(len(result), entry.span)
        elif isinstance(entry, LclDictUnpack):
            value = await evaluate(entry.value, resolver)
            if not isinstance(value, Mapping):
                raise LclEvaluationError(
                    "dictionary unpacking requires a mapping",
                    code=LanguageErrorCode.E34_DICTIONARY_UNPACKING_REQUIRES_A_MAPPING,
                )
            await merge_mapping(result, cast(Mapping[object, object], value), entry)
        else:
            raise LclEvaluationError(
                "unsupported dictionary display entry",
                code=LanguageErrorCode.E34_UNSUPPORTED_DICTIONARY_DISPLAY_ENTRY,
            )
    return result

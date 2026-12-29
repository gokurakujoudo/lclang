"""Scoped sync/async comprehension and lazy generator evaluation.

Defines ``evaluate_comprehension``, ``iterate_comprehension_items``,
``evaluate_dictionary_comprehension``, ``iterate_bindings``, ``matches_conditions``.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping
from typing import cast

from lclang.error import LanguageErrorCode, LclEvaluationError
from lclang.lang.ast import (
    LclAstNode,
    LclDictComprehension,
    LclDictUnpack,
    LclGenerator,
    LclKeyValue,
    LclListComprehension,
    LclSetComprehension,
    LclStarred,
)
from lclang.lang.ast.comprehension_nodes import LclComprehensionClause
from lclang.lang.engine.evaluator.collection_evaluation import merge_mapping, store_item
from lclang.lang.engine.evaluator.evaluation_budget import check_collection_size
from lclang.lang.engine.evaluator.evaluation_callback import EvaluateNode
from lclang.lang.engine.evaluator.name_resolver import Resolver, ScopedResolver
from lclang.lang.engine.evaluator.value_iteration import iterate_values, manage_iteration

type ComprehensionNode = (
    LclGenerator | LclListComprehension | LclSetComprehension | LclDictComprehension
)


async def evaluate_comprehension(
    node: ComprehensionNode,
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> object:
    """Evaluate a generator or materialized comprehension node.

    :param node: Comprehension AST node describing the element and clauses.
    :param resolver: Resolver providing the outer lexical scope.
    :param evaluate: Recursive evaluator for nested AST expressions.
    :returns: Lazy async iterator for generators, or materialized sequence or
       mapping for list, set, and dictionary comprehensions.

    .. note::
       Generator comprehensions defer clause and element evaluation until the
       returned iterator is consumed; other forms consume it immediately.
    """
    if isinstance(node, LclDictComprehension):
        return await evaluate_dictionary_comprehension(node, resolver, evaluate)
    stream = iterate_comprehension_items(node.element, node.clauses, resolver, evaluate)
    if isinstance(node, LclGenerator):
        return stream
    result: list[object] | set[object] = [] if isinstance(node, LclListComprehension) else set()
    async with manage_iteration(stream):
        async for item in stream:
            store_item(result, item, node.element)
    return result


async def iterate_comprehension_items(
    element: LclAstNode,
    clauses: tuple[LclComprehensionClause, ...],
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> AsyncGenerator[object]:
    """Yield sequence-comprehension elements for each matching scope.

    :param element: Element expression evaluated in every matching scope.
    :param clauses: Ordered generators and filters defining the comprehension.
    :param resolver: Resolver providing the outer lexical scope.
    :param evaluate: Recursive evaluator for element and starred expressions.
    :returns: Lazy async iterator of generated sequence values.

    .. note::
       A starred element is flattened through the shared sync/async iteration
       adapter, while an ordinary element contributes one yielded value.
    """
    async with manage_iteration(iterate_bindings(clauses, resolver, evaluate)) as bindings:
        async for scope in bindings:
            if isinstance(element, LclStarred):
                expanded = await evaluate(element.value, scope)
                items = iterate_values(expanded, owned=isinstance(element.value, LclGenerator))
                async with manage_iteration(items):
                    async for value in items:
                        yield value
            else:
                yield await evaluate(element, scope)


async def evaluate_dictionary_comprehension(
    node: LclDictComprehension,
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> dict[object, object]:
    """Materialize key-value or unpacked entries for a dictionary comprehension.

    :param node: Dictionary-comprehension AST node containing the entry form.
    :param resolver: Resolver providing the outer lexical scope.
    :param evaluate: Recursive evaluator for keys, values, and unpacked maps.
    :returns: Dictionary assembled in comprehension iteration order.
    :raises LclEvaluationError: If the head has an unsupported AST type or a
       dictionary-unpacking value is not a mapping, or the result exceeds its limit.

    .. note::
       Later entries replace earlier values for the same key, following normal
       dictionary assignment semantics.
    """
    result: dict[object, object] = {}
    bindings = iterate_bindings(node.clauses, resolver, evaluate)
    async with manage_iteration(bindings):
        async for scope in bindings:
            if isinstance(node.entry, LclKeyValue):
                key = await evaluate(node.entry.key, scope)
                result[key] = await evaluate(node.entry.value, scope)
                check_collection_size(len(result), node.entry.span)
            elif isinstance(node.entry, LclDictUnpack):
                value = await evaluate(node.entry.value, scope)
                if not isinstance(value, Mapping):
                    raise LclEvaluationError(
                        "dictionary unpacking requires a mapping",
                        code=LanguageErrorCode.E35_DICTIONARY_UNPACKING_REQUIRES_A_MAPPING,
                    )
                await merge_mapping(result, cast(Mapping[object, object], value), node.entry)
            else:
                raise LclEvaluationError(
                    "unsupported dictionary comprehension entry",
                    code=LanguageErrorCode.E35_UNSUPPORTED_DICTIONARY_COMPREHENSION_ENTRY,
                )
    return result


async def iterate_bindings(
    clauses: tuple[LclComprehensionClause, ...],
    resolver: Resolver,
    evaluate: EvaluateNode,
    index: int = 0,
) -> AsyncGenerator[Resolver]:
    """Yield lexical scopes satisfying the remaining comprehension clauses.

    :param clauses: Ordered generators and filters to traverse.
    :param resolver: Resolver for the current outer or nested scope.
    :param evaluate: Recursive evaluator for iterable and condition expressions.
    :param index: Zero-based clause position from which traversal continues.
    :returns: Lazy async iterator of fully bound matching resolvers.

    .. note::
       Each binding is layered over its parent with :class:`ScopedResolver`,
       so comprehension targets do not mutate the surrounding resolver.
    """
    if index == len(clauses):
        yield resolver
        return
    clause = clauses[index]
    iterable = await evaluate(clause.iterable, resolver)
    items = iterate_values(iterable, owned=isinstance(clause.iterable, LclGenerator))
    async with manage_iteration(items):
        async for item in items:
            scope = ScopedResolver({str(clause.target.identifier): item}, resolver)
            if await matches_conditions(clause, scope, evaluate):
                children = iterate_bindings(clauses, scope, evaluate, index + 1)
                async with manage_iteration(children):
                    async for nested in children:
                        yield nested


async def matches_conditions(
    clause: LclComprehensionClause,
    resolver: Resolver,
    evaluate: EvaluateNode,
) -> bool:
    """Evaluate one clause's filters using boolean short-circuiting.

    :param clause: Comprehension clause containing zero or more conditions.
    :param resolver: Scope in which each condition is evaluated.
    :param evaluate: Recursive evaluator for condition expressions.
    :returns: ``True`` when every condition is truthy, otherwise ``False``.

    .. note::
       Conditions stop at the first false value, so later filters are not
       evaluated for a rejected item.
    """
    for condition in clause.conditions:
        if not bool(await evaluate(condition, resolver)):
            return False
    return True

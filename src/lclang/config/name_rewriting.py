"""Persistent AST traversal for configuration name substitutions.

Defines ``rewrite_names`` and ``rewrite_child``.
"""

from collections.abc import Callable
from dataclasses import fields, replace
from typing import cast

from lclang.lang.ast import LclAstNode, LclName

type RewriteName = Callable[[LclName], LclAstNode]


def rewrite_names(node: LclAstNode, rewrite: RewriteName) -> LclAstNode:
    """Copy only the ancestors of a changed name, preserving physical spans.

    :param node: Immutable expression or child node.
    :param rewrite: Decide which name occurrences to replace.
    :returns: The original node when all child identities are unchanged.
    """
    if isinstance(node, LclName):
        return rewrite(node)
    changes: dict[str, object] = {}
    for item in fields(node):
        if item.name == "span":
            continue
        original = getattr(node, item.name)
        transformed = rewrite_child(original, rewrite)
        if transformed is not original:
            changes[item.name] = transformed
    # Each replacement belongs to its original field on the concrete node type.
    return replace(node, **changes) if changes else node  # type: ignore[arg-type]


def rewrite_child(value: object, rewrite: RewriteName) -> object:
    """Descend through AST fields and immutable tuples without touching metadata.

    :param value: One field value or tuple element.
    :param rewrite: Name substitution for this traversal.
    :returns: The original object or its changed subtree.
    """
    if isinstance(value, LclAstNode):
        return rewrite_names(value, rewrite)
    if isinstance(value, tuple):
        items = cast(tuple[object, ...], value)
        result = tuple(rewrite_child(item, rewrite) for item in items)
        return items if all(a is b for a, b in zip(items, result, strict=True)) else result
    return value

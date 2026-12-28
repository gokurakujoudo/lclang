"""Match public field patterns against a typed configuration prefix.

Defines ``get_field_prefix``, ``match_segments``, ``find_field``,
``complete_fields`` and ``complete_values``.
"""

from lclang.lang.analysis.analysis_context import Completion
from lclang.lang.analysis.query_index import FieldHint, QueryIndex
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.parser.syntax_context import SyntaxContext
from lclang.lang.types import TypeDescriptor


def get_field_prefix(context: SyntaxContext, text: str) -> str | None:
    """Distinguish a field declaration from member access in its expression.

    :param context: Parser evidence for the current cursor.
    :param text: Original source revision.
    :returns: Complete dotted segments before the identifier, or None outside a header.
    """
    if context.assignment_target is None:
        return None
    declaration = (*context.parents, context.node)[1]
    header = text[declaration.span.start.offset : context.replacement_span.start.offset]
    if ":" in header:
        return None
    return header.strip().removesuffix(".")


def match_segments(pattern: tuple[str, ...], path: tuple[str, ...]) -> bool:
    """Match one concrete spelling against the leading segments of a pattern.

    :param pattern: Field rule split at dots.
    :param path: Existing path segments, each corresponding to one pattern segment.
    :returns: Whether each segment agrees or has a wildcard in the rule.
    """
    return len(pattern) >= len(path) and all(
        left == "*" or left == right for left, right in zip(pattern, path, strict=False)
    )


def find_field(index: QueryIndex, target: str | None) -> FieldHint | None:
    """Choose the most specific expected field in this namespace.

    :param index: Frozen field rules and document alias.
    :param target: Local assignment path.
    :returns: Matching rule or None for an unconstrained input.
    """
    if not target:
        return None
    path = tuple(filter(None, (index.alias + "." + target).split(".")))
    matches = (
        field
        for field in index.fields
        if field.pattern.count(".") == len(path) - 1
        and match_segments(tuple(field.pattern.split(".")), path)
    )
    return min(matches, key=lambda field: field.pattern.count("*"), default=None)


def complete_fields(
    index: QueryIndex, parent: str, replacement: SourceSpan
) -> tuple[Completion, ...]:
    """Offer concrete names after a path, preferring more specific registrations.

    :param index: Document-scoped field suggestions.
    :param parent: Existing local segments before the current name.
    :param replacement: Identifier range or insertion point.
    :returns: At most one candidate per segment, excluding literal wildcards.
    """
    path = tuple(filter(None, (index.alias + "." + parent).split(".")))
    results: dict[str, Completion] = {}
    for field in sorted(index.fields, key=lambda rule: rule.pattern.count("*")):
        parts = tuple(field.pattern.split("."))
        if len(parts) <= len(path) or not match_segments(parts, path):
            continue
        name = parts[len(path)]
        if name == "*" or name in results:
            continue
        if len(parts) == len(path) + 1:
            description = field.description
            if field.default_display is not None:
                description = f"{description} Default {field.default_display}.".strip()
            results[name] = Completion(name, "field", name, description, replacement, field.type)
        else:
            results[name] = Completion(name, "namespace", name, "", replacement, None)
    return tuple(results.values())


def complete_values(field: FieldHint, replacement: SourceSpan) -> tuple[Completion, ...]:
    """Insert only explicitly published scalars as LCL literals.

    :param field: Matching field's public metadata.
    :param replacement: Identifier range or insertion point.
    :returns: Literal suggestions in registration order.
    """
    return tuple(
        Completion(
            repr(value),
            "value",
            repr(value),
            field.description,
            replacement,
            TypeDescriptor("literal", literals=(value,)),
        )
        for value in field.allowed_values
    )

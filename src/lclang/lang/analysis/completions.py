"""Join parser context with the visible symbols, members and expected types.

Defines ``Cursor``, ``get_name_type``, ``find_cursor``, ``complete_members``, ``complete_paths``,
``complete_names`` and ``get_completions``.
"""

from dataclasses import dataclass, replace

from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.analysis_context import AnalysisContext, Completion
from lclang.lang.analysis.field_completions import (
    complete_fields,
    complete_values,
    find_field,
    get_field_prefix,
)
from lclang.lang.analysis.member_resolution import substitute_type
from lclang.lang.analysis.query_index import FieldHint, QueryIndex, get_range
from lclang.lang.analysis.signature_help import get_call_hints
from lclang.lang.analysis.symbols import Symbol
from lclang.lang.analysis.type_compatibility import get_alternatives, make_union
from lclang.lang.common.source_location import SourcePosition, SourceSpan
from lclang.lang.engine.parser.tolerant_parse_result import TolerantParseResult
from lclang.lang.types import MemberSpec, ParameterSpec, TypeDescriptor


@dataclass(frozen=True, slots=True)
class Cursor:
    """Retain the active completion context only for the duration of one query.

    :param context: Public semantic and syntax information.
    :param prefix: Text already typed within the identifier.
    :param receiver: Original spelling before a member operator.
    :param field_prefix: Completed segments in an assignment header, if present.
    :param field: Applicable field rule for an expression.
    :param keywords: Unused keyword-capable parameters.
    """

    context: AnalysisContext
    prefix: str
    receiver: str
    field_prefix: str | None
    field: FieldHint | None
    keywords: tuple[ParameterSpec, ...]


def get_name_type(symbol: Symbol) -> TypeDescriptor:
    """Describe the expression inserted by a completion for a visible binding.

    :param symbol: Static declaration selected at the cursor.
    :returns: The enum class for its namespace, or the binding's value type.
    """
    if symbol.kind == "enum":
        return TypeDescriptor("class", name=symbol.type.name)
    return symbol.type


def find_cursor(
    index: QueryIndex, syntax: TolerantParseResult, position: SourcePosition
) -> Cursor | None:
    """Resolve a position against the original document instance.

    :param index: Frozen semantic evidence for this document.
    :param syntax: Corresponding parser result.
    :param position: Original Unicode source position.
    :returns: Context and completion inputs, or None inside comments.
    :raises LclValidationError: If the position disagrees with the source.
    """
    context = syntax.get_context_at(position)
    if context is None or context.node.kind == "string_text":
        return None
    text = syntax.source.text
    visible = index.get_visible(position.offset)
    prefix = text[context.replacement_span.start.offset : position.offset]
    replacement = context.replacement_span
    if context.node.kind in ("constant", "invalid_token"):
        replacement = context.node.span
        for parent in reversed(context.parents):
            if parent.kind != "unary" or text[parent.span.start.offset] not in "+-":
                break
            replacement = parent.span
        prefix = ""
    context = replace(context, replacement_span=detach_diagnostic_span(replacement))
    header = get_field_prefix(context, text)
    field = find_field(index, context.assignment_target) if header is None else None
    call = get_call_hints(index, context, text)
    receiver = ""
    receiver_type = None
    if context.receiver_span is not None and header is None:
        start, end = get_range(context.receiver_span)
        receiver = index.paths.get((start, end), text[start:end])
        receiver_type = index.types.get((start, end))
        if receiver_type is None:
            receiver_type = next((get_name_type(s) for s in visible if s.name == receiver), None)
    expected = call.expected
    for node in (context.node, *reversed(context.parents)):
        if node.kind in ("call", "incomplete_call"):
            break
        location = get_range(node.span)
        if location in index.expected:
            expected = expected or index.expected[location]
            break
    if expected is None and field is not None and context.call_span is None:
        expected = field.type
    semantic = AnalysisContext(context, receiver_type, expected, visible, call.signature)
    return Cursor(semantic, prefix, receiver, header, field, call.keywords)


def complete_members(
    index: QueryIndex, receiver: TypeDescriptor, replacement: SourceSpan, prefix: str
) -> tuple[Completion, ...]:
    """Project declared members onto a concrete receiver, including generic arguments.

    :param index: Nominal type declarations.
    :param receiver: Type before the dot or safe-access operator.
    :param replacement: Range of the member identifier.
    :param prefix: Already typed portion of the member name.
    :returns: Members shared across known non-null receiver alternatives.
    """
    alternatives = [t for t in get_alternatives(receiver) if t.kind not in ("none", "unknown")]
    if not alternatives:
        return ()
    tables: list[tuple[dict[str, MemberSpec], dict[str, TypeDescriptor], TypeDescriptor]] = []
    for option in alternatives:
        declaration = index.declarations.get(str(option.name))
        if declaration is None:
            return ()
        candidates = {m.name: m for m in declaration.members if m.name.startswith(prefix)}
        mapping = {
            str(v.name): a for v, a in zip(declaration.type_parameters, option.args, strict=False)
        }
        target = replace(option, kind="instance") if option.kind == "class" else option
        tables.append((candidates, mapping, target))
    members: list[Completion] = []
    for member in tables[0][0].values():
        if member.kind == "operator":
            continue
        values: list[TypeDescriptor] = []
        for candidates, mapping, target in tables:
            spec = candidates.get(member.name)
            if spec is None:
                break
            values.append(substitute_type(spec.type, mapping, target))
        else:
            members.append(
                Completion(
                    member.name,
                    member.kind,
                    member.name,
                    member.description,
                    replacement,
                    make_union(values),
                )
            )
    return tuple(members)


def complete_paths(index: QueryIndex, cursor: Cursor) -> tuple[Completion, ...]:
    """Select immediate descendants of an unshadowed proxy or environment name.

    :param index: Bindings for this document instance.
    :param cursor: Active dotted path.
    :returns: Visible path segments with their final symbol types.
    """
    parent = index.bindings.get(cursor.receiver)
    if parent is None or (parent.kind != "proxy" and parent.type.name != "Environment"):
        return ()
    root = index.bindings.get(cursor.receiver.partition(".")[0])
    if root not in cursor.context.visible_symbols:
        return ()
    span = cursor.context.syntax.replacement_span
    return tuple(
        Completion(
            symbol.name, symbol.kind, symbol.name, symbol.description, span, get_name_type(symbol)
        )
        for name, symbol in index.bindings.items()
        if name.rpartition(".")[0] == parent.qualified_name
    )


def complete_names(cursor: Cursor) -> tuple[Completion, ...]:
    """Combine optional keyword arguments, field values and visible declarations.

    :param cursor: Current expression and scope.
    :returns: Unfiltered expression suggestions.
    """
    syntax = cursor.context.syntax
    span = syntax.replacement_span
    keywords = tuple(
        Completion(p.name, "keyword", p.name + "=", p.description, span, p.type)
        for p in cursor.keywords
    )
    values = (
        complete_values(cursor.field, span) if cursor.field and syntax.call_span is None else ()
    )
    symbols = tuple(
        Completion(s.name, s.kind, s.name, s.description, span, get_name_type(s))
        for s in cursor.context.visible_symbols
    )
    return (*keywords, *values, *symbols)


def get_completions(index: QueryIndex, cursor: Cursor | None) -> tuple[Completion, ...]:
    """Choose the completion family and replace only the active identifier.

    :param index: Read-only semantic evidence for the selected source.
    :param cursor: Optional resolved context at the cursor.
    :returns: Distinct candidates whose labels match the typed prefix.
    """
    if cursor is None:
        return ()
    context = cursor.context
    span = context.syntax.replacement_span
    if cursor.field_prefix is not None:
        choices = complete_fields(index, cursor.field_prefix, span)
    elif context.syntax.receiver_span is not None:
        choices = complete_paths(index, cursor)
        if context.receiver_type:
            choices += complete_members(index, context.receiver_type, span, cursor.prefix)
    else:
        choices = complete_names(cursor)
    return tuple(
        {
            item.insert_text: item for item in choices if item.label.startswith(cursor.prefix)
        }.values()
    )

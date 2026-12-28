"""Cursor queries over original tokens and editor syntax.

Defines ``SyntaxContext``, ``find_syntax_context``, ``find_node_path``,
``find_primary_start``, ``find_call`` and ``collect_arguments``.
"""

from dataclasses import dataclass, replace

from lclang.error import LanguageErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.common.source_location import SourcePosition, SourceSpan, merge_source_spans
from lclang.lang.engine.lexer.source_tokens import SourceTokens
from lclang.lang.engine.lexer.token import CLOSERS, Token, TokenKind
from lclang.lang.engine.parser.syntax_node import SyntaxNode

# Unitless grammar categories that can end a primary or begin member access.
# They distinguish a call from grouping after an operator or an opening token.
_PRIMARY_END = frozenset(
    (
        *CLOSERS.values(),
        TokenKind.IDENTIFIER,
        TokenKind.INTEGER,
        TokenKind.FLOAT,
        TokenKind.BYTES,
        TokenKind.STRING,
        TokenKind.FSTRING,
        TokenKind.KW_NONE,
        TokenKind.KW_TRUE,
        TokenKind.KW_FALSE,
    )
)
_DOTS = (TokenKind.DOT, TokenKind.QUESTION_DOT)


@guard_constructor(LclValidationError, LanguageErrorCode.E21_EXPRESSION_PARSING_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class SyntaxContext:
    """Describe the expression, argument and replacement range at one cursor.

    :param node: Innermost syntax node at the cursor.
    :param parents: Ancestors in root-to-parent order.
    :param replacement_span: Full identifier or insertion point to replace.
    :param assignment_target: Owning qualified configuration name, if present.
    :param member_prefix: Part of the member already typed after a dot.
    :param keyword_name: Current argument label, if any.
    :param receiver_span: Original range preceding a member operator.
    :param call_span: Innermost call containing the cursor.
    :param callee_span: Callable expression before its opening parenthesis.
    :param argument_index: Zero-based current argument slot.
    :param argument_spans: Nonempty argument ranges in source order.
    :param supplied_keywords: Explicit keyword labels in source order.
    """

    node: SyntaxNode
    parents: tuple[SyntaxNode, ...]
    replacement_span: SourceSpan
    assignment_target: str | None = None
    member_prefix: str | None = None
    keyword_name: str | None = None
    receiver_span: SourceSpan | None = None
    call_span: SourceSpan | None = None
    callee_span: SourceSpan | None = None
    argument_index: int | None = None
    argument_spans: tuple[SourceSpan, ...] = ()
    supplied_keywords: tuple[str, ...] = ()


def find_node_path(root: SyntaxNode, offset: int) -> tuple[SyntaxNode, ...]:
    """Choose the deepest matching path, preferring a member over a missing closer.

    :param root: Editor tree for one document.
    :param offset: Original code-point boundary.
    :returns: Path from the document to its innermost matching node.
    """
    best: tuple[SyntaxNode, ...] = (root,)
    pending: list[tuple[SyntaxNode, ...]] = [best]
    while pending:
        path = pending.pop()
        if len(path) > len(best) or (
            len(path) == len(best) and best[-1].kind in ("invalid_token", "missing_delimiter")
        ):
            best = path
        for child in reversed(path[-1].children):
            if (
                child.kind != "missing_delimiter"
                and child.span.start.offset <= offset <= child.span.end.offset
            ):
                pending.append((*path, child))
    return best


def find_primary_start(tokens: tuple[Token, ...], end: int) -> int:
    """Walk back over a chain of attributes, calls, indexing and grouped expressions.

    :param tokens: Significant tokens at one interpolation level.
    :param end: Index of the last token in the primary.
    :returns: Index of its first token.
    """
    index = end
    while True:
        if tokens[index].kind in CLOSERS.values():
            depth = 1
            while index and depth:
                index -= 1
                kind = tokens[index].kind
                depth += int(kind in CLOSERS.values()) - int(kind in CLOSERS)
            if index and tokens[index - 1].kind in _PRIMARY_END:
                index -= 1
                continue
        if index < 2 or tokens[index - 1].kind not in _DOTS:
            return index
        index -= 2


def find_call(tokens: tuple[Token, ...], offset: int) -> tuple[int, int] | None:
    """Find the innermost enclosing call with an opening parenthesis before the cursor.

    :param tokens: Tokens at the active lexical level.
    :param offset: Original cursor offset.
    :returns: Opening and closing token indices, using the token count for a missing closer.
    """
    stack: list[int] = []
    closings: dict[int, int] = {}
    for index, token in enumerate(tokens):
        if token.kind in CLOSERS:
            stack.append(index)
        elif token.kind in CLOSERS.values() and stack:
            closings[stack.pop()] = index
    for index in range(len(tokens) - 1, 0, -1):
        token = tokens[index]
        if token.kind is not TokenKind.LPAREN or token.span.end.offset > offset:
            continue
        end = closings.get(index, len(tokens))
        if end < len(tokens) and tokens[end].span.start.offset < offset:
            continue
        if tokens[index - 1].kind in _PRIMARY_END:
            return index, end
    return None


def collect_arguments(
    context: SyntaxContext, tokens: tuple[Token, ...], offset: int, end: SourcePosition
) -> SyntaxContext:
    """Split top-level arguments, ignoring separators inside nested expressions.

    :param context: Member or identifier context already found.
    :param tokens: Significant tokens at the active lexical level.
    :param offset: Original cursor offset.
    :param end: Boundary used for an unfinished call.
    :returns: Context enriched with call coordinates when inside a call.
    """
    bounds = find_call(tokens, offset)
    if bounds is None:
        return context
    opening, closing = bounds
    callee = merge_source_spans(
        tokens[find_primary_start(tokens, opening - 1)].span, tokens[opening - 1].span
    )
    last = tokens[closing].span.end if closing < len(tokens) else end
    call = replace(callee, end=last)
    depth = slot = 0
    cuts = [opening]
    for index in range(opening + 1, closing):
        token = tokens[index]
        depth += int(token.kind in CLOSERS) - int(token.kind in CLOSERS.values())
        if not depth and token.kind is TokenKind.COMMA:
            cuts.append(index)
            slot += int(token.span.end.offset <= offset)
    cuts.append(closing)
    arguments: list[SourceSpan] = []
    keywords: list[str] = []
    keyword = None
    for number, left in enumerate(cuts[:-1]):
        part = tokens[left + 1 : cuts[number + 1]]
        if not part:
            continue
        arguments.append(merge_source_spans(part[0].span, part[-1].span))
        if (
            len(part) > 1
            and part[0].kind is TokenKind.IDENTIFIER
            and part[1].kind is TokenKind.EQUAL
        ):
            keywords.append(part[0].lexeme)
            if number == slot:
                keyword = part[0].lexeme
    return replace(
        context,
        callee_span=callee,
        call_span=call,
        argument_index=slot,
        argument_spans=tuple(arguments),
        supplied_keywords=tuple(keywords),
        keyword_name=keyword,
    )


def find_syntax_context(
    root: SyntaxNode, source: SourceTokens, position: SourcePosition, target: str | None
) -> SyntaxContext:
    """Resolve the syntactic path, active member and call at a validated position.

    :param root: Document syntax root.
    :param source: Tokens and nested interpolation streams.
    :param position: Original cursor position.
    :param target: Owning configuration name, if present.
    :returns: Cursor context without any runtime lookup.
    """
    offset = position.offset
    path = find_node_path(root, offset)
    node, parents = path[-1], path[:-1]
    tokens = source.tokens
    end = root.span.end
    if root.kind == "config":
        if len(path) == 1:
            tokens = ()
        else:
            declaration = path[1].span
            tokens = tuple(
                t
                for t in tokens
                if declaration.start.offset <= t.span.start.offset < declaration.end.offset
            )
            end = declaration.end
    levels = [(tokens, end)]
    for stream in source.field_streams:
        if stream[0].span.start.offset <= offset <= stream[-1].span.end.offset:
            tokens, end = stream[:-1], stream[-1].span.end
            levels.append((tokens, end))
    index = sum(token.span.end.offset <= offset for token in tokens)
    replacement = SourceSpan(source.origin, position, position, snapshot=root.span.snapshot)
    for candidate in (index, index - 1):
        if 0 <= candidate < len(tokens):
            token = tokens[candidate]
            if (
                token.kind is TokenKind.IDENTIFIER
                and token.span.start.offset <= offset <= token.span.end.offset
            ):
                replacement, index = token.span, candidate
                break
    receiver = prefix = None
    if index >= 2 and tokens[index - 1].kind in _DOTS:
        receiver = merge_source_spans(
            tokens[find_primary_start(tokens, index - 2)].span, tokens[index - 2].span
        )
        prefix = source.source.text[replacement.start.offset : offset]
    context = SyntaxContext(node, parents, replacement, target, prefix, receiver_span=receiver)
    for tokens, end in reversed(levels):
        context = collect_arguments(context, tokens, offset, end)
        if context.call_span is not None:
            break
    return context

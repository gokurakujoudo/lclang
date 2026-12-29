"""Bounded repairs for unfinished expression streams.

Defines ``recover_expression``, ``recover_lexical_regions``,
``skip_detached_member`` and ``recover_atoms``.
"""

from dataclasses import replace

from lclang.error import LclError, LclSyntaxError
from lclang.lang.ast import LclAstNode
from lclang.lang.common.source_location import SourceSpan, merge_source_spans
from lclang.lang.engine.lexer.token import Token, TokenKind
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT
from lclang.lang.engine.parser.pratt_parser import parse_tokens
from lclang.lang.engine.parser.syntax_node import SyntaxNode, project_expression
from lclang.lang.engine.parser.token_repairs import MEMBER_ACCESS, NEEDS_OPERAND, prepare_repairs


def skip_detached_member(stream: tuple[Token, ...], start: int) -> int:
    """Avoid binding a member as a free variable after a broken access.

    :param stream: Tokens with a final EOF sentinel.
    :param start: Index after a dot, possibly across a rejected lexical region.
    :returns: Next usable index after any intervening operators and member name.
    """
    while stream[start].kind in NEEDS_OPERAND:
        start += 1
    return start + int(stream[start].kind is TokenKind.IDENTIFIER)


def recover_atoms(stream: tuple[Token, ...]) -> tuple[SyntaxNode, tuple[LclAstNode, ...]]:
    """Retain usable names and values when the surrounding structure cannot be repaired.

    :param stream: Damaged expression and its EOF marker.
    :returns: Error root and independently parsed atoms, bounded by the recovery limit.
    """
    syntax: list[SyntaxNode] = []
    fragments: list[LclAstNode] = []
    index = 0
    limit = min(len(stream) - 1, RECOVERY_LIMIT)
    while index < limit:
        start = index
        token = stream[index]
        index += 1
        if token.kind in MEMBER_ACCESS:
            index = skip_detached_member(stream, index)
            continue
        if token.kind is TokenKind.IDENTIFIER and stream[index].kind is TokenKind.EQUAL:
            continue
        if token.kind not in (
            TokenKind.IDENTIFIER,
            TokenKind.INTEGER,
            TokenKind.STRING,
            TokenKind.FLOAT,
            TokenKind.KW_TRUE,
            TokenKind.KW_FALSE,
            TokenKind.KW_NONE,
            TokenKind.BYTES,
        ):
            continue
        while (
            index + 1 < limit
            and stream[index].kind in MEMBER_ACCESS
            and stream[index + 1].kind is TokenKind.IDENTIFIER
        ):
            index += 2
        root = parse_tokens([*stream[start:index], stream[-1]])
        syntax.append(project_expression(root, {})[0])
        fragments.append(root)
    span = merge_source_spans(stream[0].span, stream[-1].span)
    return SyntaxNode("error_expression", span, tuple(syntax)), tuple(fragments)


def recover_expression(stream: tuple[Token, ...]) -> tuple[SyntaxNode, tuple[LclAstNode, ...]]:
    """Reuse the strict parser for a repaired expression, never exposing its temporary AST.

    :param stream: Significant tokens ending at the fragment boundary.
    :returns: Editor syntax and complete subtrees untouched by repairs.
    """
    repairs: dict[int, SyntaxNode] = {}
    tokens, has_gaps = prepare_repairs(stream, repairs)
    if not tokens:
        return recover_atoms(stream)
    try:
        root = parse_tokens(tokens)
    except LclError:
        return recover_atoms(stream)
    syntax, fragments = project_expression(root, repairs)
    if has_gaps:
        syntax = SyntaxNode("error_expression", syntax.span, (syntax,))
    return syntax, fragments


def recover_lexical_regions(
    stream: tuple[Token, ...], errors: list[LclSyntaxError], span: SourceSpan
) -> tuple[SyntaxNode, tuple[LclAstNode, ...]]:
    """Separate rejected lexical ranges so valid neighbors never merge across a gap.

    :param stream: Legal tokens from the original input, followed by EOF.
    :param errors: Lexical errors in source order.
    :param span: Extent of the containing expression.
    :returns: Editor tree and usable fragments adjacent to rejected tokens.
    """
    children: list[SyntaxNode] = []
    fragments: list[LclAstNode] = []
    index = 0
    for error in errors:
        bad = error.span or span
        first = index
        member_pending = False
        while stream[index].span.start.offset < bad.start.offset:
            kind = stream[index].kind
            if kind not in NEEDS_OPERAND:
                member_pending = kind in MEMBER_ACCESS
            index += 1
        stop = index
        if stream[index].kind is TokenKind.EQUAL and stream[index - 1].kind is TokenKind.IDENTIFIER:
            stop -= 1
        if first < stop:
            end = Token(TokenKind.EOF, "", replace(bad, end=bad.start))
            syntax, complete = recover_expression((*stream[first:stop], end))
            children.append(syntax)
            fragments.extend(complete)
        children.append(SyntaxNode("invalid_token", bad))
        if member_pending:
            index = skip_detached_member(stream, index)
    if index < len(stream) - 1:
        syntax, complete = recover_expression(stream[index:])
        children.append(syntax)
        fragments.extend(complete)
    return SyntaxNode("error_expression", span, tuple(children)), tuple(fragments)

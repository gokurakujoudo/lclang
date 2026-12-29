"""Bounded repairs for unfinished expression streams.

Defines ``recover_expression``, ``prepare_repairs``, ``make_placeholder``,
``recover_lexical_regions`` and ``recover_atoms``.
"""

from dataclasses import replace

from lclang.error import LclError, LclSyntaxError
from lclang.lang.ast import LclAstNode
from lclang.lang.common.source_location import SourceSpan, merge_source_spans
from lclang.lang.engine.lexer.token import CLOSERS, Token, TokenKind
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT
from lclang.lang.engine.parser.pratt_parser import parse_tokens
from lclang.lang.engine.parser.syntax_node import SyntaxNode, project_expression

# Unitless token spellings identify gaps that can accept a temporary name.
# The ordinary parser still decides whether the proposed expression is valid.
_NEEDS_OPERAND = frozenset(
    TokenKind(symbol)
    for symbol in (
        "+",
        "-",
        "*",
        "**",
        "/",
        "//",
        "%",
        "@",
        "<<",
        ">>",
        "&",
        "|",
        "^",
        "~",
        "<",
        "<=",
        ">",
        ">=",
        "==",
        "!=",
        "=",
        "??",
        "->",
        "and",
        "or",
        "not",
        "in",
        "is",
        "if",
        "else",
        ":",
    )
)


def make_placeholder(
    boundary: SourceSpan, kind: str, expected: str, repairs: dict[int, SyntaxNode]
) -> Token:
    """Create a zero-width parser token and record how to remove it from the result.

    :param boundary: First actual token after the missing input.
    :param kind: Editor category describing the gap.
    :param expected: Missing spelling or syntactic category.
    :param repairs: Output table keyed by distinct virtual position identities.
    :returns: Temporary token used only by the ordinary parser.
    """
    point = replace(boundary.start)
    span = SourceSpan(boundary.origin, point, point, snapshot=boundary.snapshot)
    repairs[id(point)] = SyntaxNode(kind, span, expected=(expected,))
    if kind == "missing_delimiter":
        return Token(TokenKind(expected), expected, span)
    return Token(TokenKind.IDENTIFIER, "missing", span)


def prepare_repairs(
    stream: tuple[Token, ...], repairs: dict[int, SyntaxNode]
) -> tuple[list[Token], bool]:
    """Offer one bounded sequence of missing operands, members and closing tokens.

    :param stream: Original significant tokens ending at an EOF sentinel.
    :param repairs: Destination for virtual positions and editor markers.
    :returns: Temporary tokens and whether a call has empty argument slots.
        An empty token list signals that the recovery budget was exceeded.
    """
    tokens: list[Token] = []
    closers: list[TokenKind] = []
    named: set[int] = set()
    calls: set[int] = set()
    has_gaps = False
    for token in stream:
        kind = token.kind
        previous = tokens[-1].kind if tokens else None
        if kind in (
            *CLOSERS.values(),
            TokenKind.EOF,
            TokenKind.COMMA,
            TokenKind.KW_FOR,
            TokenKind.KW_IF,
        ):
            if previous in (TokenKind.DOT, TokenKind.QUESTION_DOT):
                tokens.append(
                    make_placeholder(token.span, "incomplete_member_access", "identifier", repairs)
                )
            elif (
                kind is TokenKind.COMMA
                and previous in (TokenKind.LPAREN, TokenKind.COMMA)
                and len(closers) in calls
                and len(closers) not in named
            ):
                has_gaps = True
                tokens.append(
                    make_placeholder(token.span, "missing_expression", "expression", repairs)
                )
            elif previous in _NEEDS_OPERAND or (
                kind is TokenKind.EOF
                and (
                    previous in CLOSERS
                    or previous is None
                    # After a keyword a positional placeholder would invalidate
                    # the call. Close the trailing comma and retain the callee.
                    or previous is TokenKind.COMMA
                    and len(closers) not in named
                )
            ):
                tokens.append(
                    make_placeholder(token.span, "missing_expression", "expression", repairs)
                )
        if kind in CLOSERS:
            closers.append(CLOSERS[kind])
            if kind is TokenKind.LPAREN and previous in (
                TokenKind.IDENTIFIER,
                TokenKind.RPAREN,
                TokenKind.RBRACKET,
                TokenKind.RBRACE,
            ):
                calls.add(len(closers))
        elif (
            (
                kind is TokenKind.EQUAL
                or kind is TokenKind.DOUBLE_STAR
                and previous in (TokenKind.LPAREN, TokenKind.COMMA)
            )
            and closers
            and closers[-1] is TokenKind.RPAREN
        ):
            named.add(len(closers))
        elif kind in CLOSERS.values() and closers:
            named.discard(len(closers))
            calls.discard(len(closers))
            expected = closers.pop()
            if expected != kind:
                token = make_placeholder(token.span, "missing_delimiter", expected.value, repairs)
        if len(repairs) + len(closers) > RECOVERY_LIMIT:
            return [], False
        if kind is TokenKind.EOF:
            for closer in reversed(closers):
                tokens.append(
                    make_placeholder(token.span, "missing_delimiter", closer.value, repairs)
                )
        tokens.append(token)
    return tokens, has_gaps


def recover_atoms(stream: tuple[Token, ...]) -> tuple[SyntaxNode, tuple[LclAstNode, ...]]:
    """Retain usable names and values when the surrounding structure cannot be repaired.

    :param stream: Damaged expression and its EOF marker.
    :returns: Error root and independently parsed atoms, bounded by the recovery limit.
    """
    syntax: list[SyntaxNode] = []
    fragments: list[LclAstNode] = []
    for index, token in enumerate(stream[:RECOVERY_LIMIT]):
        # The EOF sentinel also precedes index zero via negative indexing.
        # A member or keyword label alone is never a free variable.
        if token.kind is TokenKind.IDENTIFIER and (
            stream[index - 1].kind in (TokenKind.DOT, TokenKind.QUESTION_DOT)
            or stream[index + 1].kind is TokenKind.EQUAL
        ):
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
        root = parse_tokens([token, stream[-1]])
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
        while stream[index].span.start.offset < bad.start.offset:
            index += 1
        if first < index:
            end = Token(TokenKind.EOF, "", replace(bad, end=bad.start))
            syntax, complete = recover_expression((*stream[first:index], end))
            children.append(syntax)
            fragments.extend(complete)
        children.append(SyntaxNode("invalid_token", bad))
    if index < len(stream) - 1:
        syntax, complete = recover_expression(stream[index:])
        children.append(syntax)
        fragments.extend(complete)
    return SyntaxNode("error_expression", span, tuple(children)), tuple(fragments)

"""Temporary parser tokens for missing call arguments, members and delimiters.

Defines ``prepare_repairs``, ``make_placeholder``, ``MEMBER_ACCESS`` and
``NEEDS_OPERAND``.
"""

from dataclasses import replace

from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.lexer.token import CLOSERS, Token, TokenKind
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT
from lclang.lang.engine.parser.syntax_node import SyntaxNode

# These unitless punctuation kinds start a member access, even in a damaged call.
MEMBER_ACCESS = (TokenKind.DOT, TokenKind.QUESTION_DOT)

# Unitless token spellings identify gaps that can accept a temporary name.
# The ordinary parser still decides whether the proposed expression is valid.
NEEDS_OPERAND = frozenset(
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
            if previous in MEMBER_ACCESS:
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
            elif previous in NEEDS_OPERAND or (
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

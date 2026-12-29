"""Immutable token kinds and source-aware token values.

Defines ``TokenKind``, ``Token``, ``CLOSERS`` and ``build_opening_locations``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from lclang.error import LanguageErrorCode, RelatedLocation
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.common.identifiers import SourceName
from lclang.lang.common.source_location import SourceOrigin, SourceSpan


class TokenKind(StrEnum):
    """Classify lexical values in the version-one LCL grammar.

    .. note::
       Enum values are diagnostic labels and exact fixed-token spellings.
    """

    # Unitless token labels follow the lexer grammar; distinct names separate literal, keyword,
    # punctuation and stream-boundary tokens.
    IDENTIFIER = "identifier"
    INTEGER = "integer"
    FLOAT = "float"
    STRING = "string"
    BYTES = "bytes"
    FSTRING = "f-string"
    KW_AND = "and"
    KW_OR = "or"
    KW_NOT = "not"
    KW_IF = "if"
    KW_ELSE = "else"
    KW_FOR = "for"
    KW_IN = "in"
    KW_IS = "is"
    KW_TRUE = "true"
    KW_FALSE = "false"
    KW_NONE = "none"
    KW_RAISE = "raise"
    KW_TRY = "try"
    KW_EXCEPT = "except"
    KW_FINALLY = "finally"
    KW_ASSERT = "assert"
    KW_WITH = "with"
    KW_AS = "as"
    LPAREN = "("
    RPAREN = ")"
    LBRACKET = "["
    RBRACKET = "]"
    LBRACE = "{"
    RBRACE = "}"
    COMMA = ","
    COLON = ":"
    DOT = "."
    PLUS = "+"
    MINUS = "-"
    STAR = "*"
    DOUBLE_STAR = "**"
    SLASH = "/"
    DOUBLE_SLASH = "//"
    PERCENT = "%"
    AT = "@"
    LEFT_SHIFT = "<<"
    RIGHT_SHIFT = ">>"
    AMPERSAND = "&"
    PIPE = "|"
    CARET = "^"
    TILDE = "~"
    LESS = "<"
    LESS_EQUAL = "<="
    GREATER = ">"
    GREATER_EQUAL = ">="
    EQUAL_EQUAL = "=="
    NOT_EQUAL = "!="
    EQUAL = "="
    QUESTION_DOT = "?."
    DOUBLE_QUESTION = "??"
    ARROW = "->"  # Function signature separator.
    # Unitless token labels follow the lexer grammar; distinct names separate literal, keyword,
    # punctuation and stream-boundary tokens.
    NEWLINE = "newline"
    EOF = "end of input"


# These unitless grammar token pairs also govern configuration continuation
# and delimiters inside interpolated strings.
CLOSERS = {
    TokenKind.LPAREN: TokenKind.RPAREN,
    TokenKind.LBRACKET: TokenKind.RBRACKET,
    TokenKind.LBRACE: TokenKind.RBRACE,
}


def build_opening_locations(kind: TokenKind, span: SourceSpan) -> tuple[RelatedLocation, ...]:
    """Explain a missing or mismatched closer using only known punctuation.

    :param kind: Kind of the unpaired opening token.
    :param span: Range of the opening character in the original source.
    :returns: A detached range, or no hint if the origin cannot be safely retained.

    Strict parsing accepts a wider range of host origins than detached
    diagnostics. Never let optional evidence replace the primary error.
    """
    try:
        origin = span.origin
        if type(origin) is SourceOrigin and issubclass(type(origin.name), str):
            name = SourceName(str.__str__(origin.name))
            span = SourceSpan(SourceOrigin(name, origin.path), span.start, span.end)
        return (RelatedLocation(span, f"Opening '{kind}' expects '{CLOSERS[kind]}'."),)
    except LclValidationError:
        return ()


@guard_constructor(LclValidationError, LanguageErrorCode.E15_TOKEN_CONSTRUCTION_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class Token:
    """Represent an exact lexical slice and its source range.

    :param kind: Stable lexical classification.
    :param lexeme: Exact source text consumed for the token.
    :param span: Half-open source range of the lexeme.
    :param value: Decoded literal payload, otherwise `None`.

    .. note::
       Non-literal tokens always use ``None`` as their decoded value.
    """

    kind: TokenKind
    lexeme: str
    span: SourceSpan
    value: object | None = None

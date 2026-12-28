"""Original token and layout ranges for a single source revision.

Defines ``SourceTokens``, ``scan_source_tokens``, ``iter_field_tokens``,
``iter_replacement_fields`` and ``restore_lexeme``.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from lclang.error import LanguageErrorCode, LclSyntaxError, LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.lang.common.source_index import SourceIndex
from lclang.lang.common.source_location import SourceOrigin, SourceSnapshot, SourceSpan
from lclang.lang.engine.lexer.fstring_parts import FStringField, FStringValue
from lclang.lang.engine.lexer.token import Token, TokenKind
from lclang.lang.engine.lexer.token_scanner import InternalScanner


@guard_constructor(LclValidationError, LanguageErrorCode.E11_TOKEN_SCANNING_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class SourceTokens:
    """Keep lexical ranges tied to the document and revision that produced them.

    :param origin: Source identity shared by all spans.
    :param revision: Host document revision, independent of the grammar version.
    :param source: Coordinate index over the exact original text.
    :param tokens: Outer tokens excluding newline and end-of-input markers.
    :param field_tokens: Tokens nested inside f-string expressions and format fields.
    :param comments: Comment ranges excluding the terminating newline.
    :param newlines: Physical line breaks, including those within multiline literals.
    """

    origin: SourceOrigin
    revision: str
    source: SourceIndex
    tokens: tuple[Token, ...] = field(repr=False)
    field_tokens: tuple[Token, ...] = field(repr=False)
    comments: tuple[SourceSpan, ...]
    newlines: tuple[SourceSpan, ...]


@guard_failure(LclSyntaxError, LanguageErrorCode.E11_TOKEN_SCANNING_NATIVE_FAILURE)
def scan_source_tokens(
    text: str,
    *,
    origin: SourceOrigin,
    revision: str = "",
    source: SourceIndex | None = None,
    comment_offsets: tuple[tuple[int, int], ...] = (),
    line_breaks: str = "\r\n",
) -> SourceTokens:
    """Collect source ranges before any semantic substitutions.

    :param text: Complete document or its same-width masked form.
    :param origin: Source identity for the document.
    :param revision: Caller-supplied document revision.
    :param source: Original document index when the input contains masked punctuation.
    :param comment_offsets: Half-open ranges of comments already masked by the adapter.
    :param line_breaks: Physical separators used by the document index.
    :returns: Immutable token and layout ranges for this revision.
    :raises LclSyntaxError: If tokenization fails in the text or a replacement field.
    """
    source = source or SourceIndex(text)
    snapshot = SourceSnapshot(source.text, source.get_position_at(0))
    comments = [
        SourceSpan(
            origin, source.get_position_at(start), source.get_position_at(end), snapshot=snapshot
        )
        for start, end in comment_offsets
    ]
    newlines: list[SourceSpan] = []
    scanner = InternalScanner(
        text,
        origin,
        snapshot=snapshot,
        comments=comments,
        newlines=newlines,
        line_breaks=line_breaks,
    )
    tokens = tuple(
        restore_lexeme(token, source)
        for token in scanner.scan()
        if token.kind not in (TokenKind.NEWLINE, TokenKind.EOF)
    )
    fields = tuple(
        child
        for token in tokens
        for child in iter_field_tokens(token, source, snapshot, line_breaks)
    )
    comments.sort(key=lambda span: span.start.offset)
    return SourceTokens(origin, revision, source, tokens, fields, tuple(comments), tuple(newlines))


def restore_lexeme(token: Token, source: SourceIndex) -> Token:
    """Pair the decoded value with the exact spelling before masking.

    :param token: Token read from a possibly masked document.
    :param source: Original text with unchanged code-point offsets.
    :returns: A token with its original spelling and the scanner's decoded value.
    """
    lexeme = source.text[token.span.start.offset : token.span.end.offset]
    return token if lexeme == token.lexeme else replace(token, lexeme=lexeme)


def iter_replacement_fields(value: FStringValue) -> Iterator[FStringField]:
    """Visit fields in source order, including those nested in a format specification.

    :param value: Lexical f-string parts with offsets relative to the opening quote.
    :returns: Fields sharing the same outer opening quote.
    """
    for part in value.parts:
        if isinstance(part, FStringField):
            yield part
            if part.format_spec is not None:
                yield from iter_replacement_fields(part.format_spec)


def iter_field_tokens(
    token: Token, source: SourceIndex, snapshot: SourceSnapshot, line_breaks: str
) -> Iterator[Token]:
    """Tokenize f-string fields at their original document coordinates.

    :param token: Outer lexical token, possibly another nested f-string.
    :param source: Complete source index for translating field offsets.
    :param snapshot: Original document shared with the outer token.
    :param line_breaks: Physical separators for fields spanning several lines.
    :returns: Field tokens in source order, excluding newline and end markers.
    :raises LclSyntaxError: If a field contains an invalid lexical sequence.
    """
    if not isinstance(token.value, FStringValue):
        return
    quote = next(i for i, char in enumerate(token.lexeme) if char in "'\"")
    for part in iter_replacement_fields(token.value):
        start = source.get_position_at(
            token.span.start.offset + quote + (part.expression_offset or 0)
        )
        nested = InternalScanner(
            part.expression,
            token.span.origin,
            base_offset=start.offset,
            line=start.line,
            column=start.column,
            snapshot=snapshot,
            line_breaks=line_breaks,
        ).scan()
        for child in nested:
            if child.kind not in (TokenKind.NEWLINE, TokenKind.EOF):
                yield restore_lexeme(child, source)
                yield from iter_field_tokens(child, source, snapshot, line_breaks)

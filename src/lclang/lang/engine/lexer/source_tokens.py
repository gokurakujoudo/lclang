"""Original token and layout ranges for a single source revision.

Defines ``SourceTokens``, ``scan_source_tokens``, ``iter_field_tokens``,
``iter_replacement_fields``, ``restore_lexeme``, ``scan_editable_tokens``,
``iter_field_sources`` and ``iter_unfinished_fields``.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from lclang.error import FStringScanError, LanguageErrorCode, LclSyntaxError, LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.lang.common.source_index import SourceIndex
from lclang.lang.common.source_location import (
    SourceOrigin,
    SourcePosition,
    SourceSnapshot,
    SourceSpan,
)
from lclang.lang.engine.lexer.fstring_parts import FStringField, FStringValue
from lclang.lang.engine.lexer.fstring_scanner import InternalFStringScanner
from lclang.lang.engine.lexer.token import Token, TokenKind
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT, InternalScanner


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
    :param field_streams: Individual editor field streams with their own EOF markers.
    """

    origin: SourceOrigin
    revision: str
    source: SourceIndex
    tokens: tuple[Token, ...] = field(repr=False)
    field_tokens: tuple[Token, ...] = field(repr=False)
    comments: tuple[SourceSpan, ...]
    newlines: tuple[SourceSpan, ...]
    field_streams: tuple[tuple[Token, ...], ...] = field(default=(), repr=False)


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


def iter_field_sources(tokens: tuple[Token, ...]) -> Iterator[tuple[int, str]]:
    """Find the exact contents of complete replacement fields.

    :param tokens: Significant tokens from one lexical level.
    :returns: Absolute source offsets and the corresponding expression text.
    """
    for token in tokens:
        if isinstance(token.value, FStringValue):
            quote = next(i for i, char in enumerate(token.lexeme) if char in "'\"")
            for field in iter_replacement_fields(token.value):
                yield token.span.start.offset + quote + (
                    field.expression_offset or 0
                ), field.expression


def iter_unfinished_fields(
    errors: list[LclSyntaxError], text: str, base: int
) -> Iterator[tuple[int, str]]:
    """Recover the open field while the user is still typing an f-string.

    :param errors: Failures produced by scanning this fragment.
    :param text: Same-width fragment supplied to the scanner.
    :param base: Offset of the fragment in the full source.
    :returns: Field expression starts and their available input.
    """
    for error in errors:
        cause = error.__cause__
        if error.span is None or cause is None or not isinstance(cause.__cause__, FStringScanError):
            continue
        start = error.span.start.offset
        fragment = text[start - base : error.span.end.offset - base]
        quote = next(i for i, char in enumerate(fragment) if char in "'\"")
        scanner = InternalFStringScanner(fragment, quote, raw="r" in fragment[:quote].lower())
        try:
            scanner.scan()
        except FStringScanError:
            for closer, opening in reversed(scanner.openings):
                if closer is TokenKind.RBRACE:
                    yield start + opening + 1, fragment[opening + 1 :]
                    break


def scan_editable_tokens(
    text: str,
    source: SourceIndex,
    origin: SourceOrigin,
    start: SourcePosition,
    revision: str,
    *,
    line_breaks: str = "\r\n",
) -> tuple[SourceTokens, Token, list[LclSyntaxError], list[list[LclSyntaxError]]]:
    """Collect recoverable tokens and nested fields in document coordinates.

    :param text: Expression fragment, optionally masked without changing its length.
    :param source: Index of the complete original document.
    :param origin: Source identity shared by all tokens.
    :param start: Physical location of fragment offset zero.
    :param revision: Document version supplied by the caller.
    :param line_breaks: Recognized separators in the enclosing document.
    :returns: Tokens and layout, the final sentinel, outer failures and failures per field.
    """
    comments: list[SourceSpan] = []
    newlines: list[SourceSpan] = []
    snapshot = SourceSnapshot(source.text, source.get_position_at(0))
    errors: list[LclSyntaxError] = []
    scanner = InternalScanner(
        text,
        origin,
        base_offset=start.offset,
        line=start.line,
        column=start.column,
        snapshot=snapshot,
        comments=comments,
        newlines=newlines,
        line_breaks=line_breaks,
    )
    scanned = scanner.scan_recovering(errors)
    tokens = tuple(
        restore_lexeme(token, source)
        for token in scanned
        if token.kind not in (TokenKind.NEWLINE, TokenKind.EOF)
    )
    streams: list[tuple[Token, ...]] = []
    rejected: list[list[LclSyntaxError]] = []
    pending = list(iter_field_sources(tokens))
    pending.extend(iter_unfinished_fields(errors, text, start.offset))
    for offset, expression in pending:
        point = source.get_position_at(offset)
        field_errors: list[LclSyntaxError] = []
        nested = InternalScanner(
            expression,
            origin,
            base_offset=offset,
            line=point.line,
            column=point.column,
            snapshot=snapshot,
            line_breaks=line_breaks,
        )
        stream = tuple(
            restore_lexeme(token, source)
            for token in nested.scan_recovering(field_errors)
            if token.kind is not TokenKind.NEWLINE
        )
        streams.append(stream)
        rejected.append(field_errors)
        pending.extend(iter_field_sources(stream))
        if len(streams) < RECOVERY_LIMIT:
            pending.extend(iter_unfinished_fields(field_errors, expression, offset))
    fields = tuple(
        sorted(
            (token for stream in streams for token in stream[:-1]),
            key=lambda t: t.span.start.offset,
        )
    )
    result = SourceTokens(
        origin, revision, source, tokens, fields, tuple(comments), tuple(newlines), tuple(streams)
    )
    return result, scanned[-1], errors, rejected

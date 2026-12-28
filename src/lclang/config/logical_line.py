"""Physical and logical lines in `.lclcfg` text.

Defines ``CONFIG_LINE_BREAKS``, ``ConfigSourceIndex``, ``LogicalLine``, ``scan_logical_lines``,
``split_physical_lines``, ``mask_physical_line``, ``mask_config_markers``,
``comment_offset``, ``mask_declaration_marker`` and ``collect_declaration``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace

from lclang.config.definition_continuation import continues_expression, starts_definition
from lclang.config.source_coordinate import physical_end, span_for_physical
from lclang.error import ConfigurationErrorCode, InternalLiteralScanError, LclConfigError
from lclang.error.configuration_exception import LclConfigSyntaxError
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.error.verbose_diagnostic import internal_masked_scope
from lclang.lang.common.source_index import SourceIndex
from lclang.lang.common.source_location import (
    SourceOrigin,
    SourcePosition,
    SourceSnapshot,
    SourceSpan,
)
from lclang.lang.engine.lexer import TokenKind
from lclang.lang.engine.lexer.literal_scanner import scan_literal

# Unitless physical line separators recognized by str.splitlines() in configuration files.
# The lexer and the coordinate index must agree even when a comment precedes a separator.
CONFIG_LINE_BREAKS = "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"


class ConfigSourceIndex(SourceIndex):
    """Locate tokens using the same physical boundaries as configuration declarations.

    :param text: Original configuration source, including all physical separators.
    :raises LclValidationError: If the source is not a string.
    """

    __slots__ = ()
    _line_breaks = CONFIG_LINE_BREAKS


@guard_constructor(
    LclValidationError, ConfigurationErrorCode.E12_CONFIG_LINE_SCANNING_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class LogicalLine:
    """Hold one position-preserving logical declaration.

    :param text: Comment-masked text including retained newline sequences.
    :param start: Physical position of the first character.
    :param span: Complete physical range occupied by the declaration.
    :param continued: Whether the declaration spans multiple physical lines.

    .. note::
       Masking retains source width so downstream token spans remain physical.
    """

    text: str
    start: SourcePosition
    span: SourceSpan
    continued: bool = False


def scan_logical_lines(
    text: str, origin: SourceOrigin, *, comments: list[tuple[int, int]] | None = None
) -> Iterator[LogicalLine]:
    """Yield each declaration before scanning the next one to preserve error order.

    :param text: Complete Unicode configuration source.
    :param origin: Origin attached to emitted spans and failures.
    :param comments: Optional destination for half-open comment offsets.
    :returns: An iterator over meaningful comment-masked logical lines.
    :raises LclConfigSyntaxError: If a continuation is empty or changes style.

    .. note::
       Blank lines are ignored only outside active continuation chains.
    """
    physical = split_physical_lines(text)
    snapshot = SourceSnapshot(text, SourcePosition(1, 1, 0))
    index = 0
    while index < len(physical):
        masked, marker = mask_physical_line(
            physical[index][0], offset=physical[index][3], comments=comments
        )
        if not masked.strip():
            index += 1
            continue
        with internal_masked_scope(masked.partition(":")[0].rstrip().endswith("!")):
            declaration, index = collect_declaration(
                physical, index, masked, marker, origin, snapshot, comments
            )
        yield declaration


@guard_failure(LclConfigError, ConfigurationErrorCode.E12_CONFIG_LINE_SCANNING_NATIVE_FAILURE)
def collect_declaration(
    physical: list[tuple[str, str, int, int]],
    index: int,
    masked: str,
    marker: bool,
    origin: SourceOrigin,
    snapshot: SourceSnapshot,
    comments: list[tuple[int, int]] | None = None,
    *,
    restart: Callable[[list[str], str, list[TokenKind]], bool] | None = None,
) -> tuple[LogicalLine, int]:
    """Read one declaration, choosing the style at its first continued break.

    :param physical: Source lines with their original coordinates.
    :param index: Zero-based index of the first line.
    :param masked: First line with its comment and marker replaced by spaces.
    :param marker: Whether the first line ends with an explicit backslash.
    :param origin: Owner of the declaration.
    :param snapshot: Original file text for diagnostics.
    :param comments: Optional destination for comments within continuation fragments.
    :param restart: Optional editor check for an impossible continuation before a header.
    :returns: Combined declaration with its full span and the next unread index.
    :raises LclConfigSyntaxError: If a continuation is empty or changes style.
    """
    pieces: list[str] = []
    closers: list[TokenKind] = []
    start = SourcePosition(physical[index][2], 1, physical[index][3])
    explicit = marker
    definition = starts_definition(masked)
    fragment = masked.partition(":")[2]
    while True:
        content, newline, number, offset = physical[index]
        pieces.append(masked + newline)
        implicit = definition and continues_expression(fragment, closers)
        if not marker and not implicit:
            break
        if index + 1 == len(physical):
            if not marker:
                break
            raise LclConfigSyntaxError(
                "continued definition requires another physical line",
                span=SourceSpan(origin, start, physical_end(physical[index]), snapshot=snapshot),
                code=ConfigurationErrorCode.E12_CONTINUED_DEFINITION_REQUIRES_ANOTHER_PHYSICAL_LINE,
            )
        following = physical[index + 1][0]
        if not marker and (
            starts_definition(following, nested=bool(closers))
            or (restart is not None and not explicit and restart(pieces, following, closers))
        ):
            # Keep the parser's EOF on the incomplete expression, away from the next value.
            pieces[-1] = masked.rstrip()
            break
        if marker != explicit:
            column = len(content[: comment_offset(content)].rstrip())
            point = SourcePosition(number, column, offset + column - 1)
            raise LclConfigSyntaxError(
                "cannot mix explicit and implicit continuation in one definition",
                span=SourceSpan(origin, point, point, snapshot=snapshot),
                code=ConfigurationErrorCode.E12_MIXED_CONTINUATION_STYLES,
            )
        index += 1
        masked, marker = mask_physical_line(
            physical[index][0], offset=physical[index][3], comments=comments
        )
        if not masked.strip():
            raise LclConfigSyntaxError(
                "blank or comment-only continuation fragment",
                span=replace(span_for_physical(origin, physical[index]), snapshot=snapshot),
                code=ConfigurationErrorCode.E12_BLANK_OR_COMMENT_ONLY_CONTINUATION_FRAGMENT,
            )
        fragment = masked
    span = SourceSpan(origin, start, physical_end(physical[index]), snapshot=snapshot)
    return LogicalLine("".join(pieces), start, span, len(pieces) > 1), index + 1


@guard_failure(LclConfigError, ConfigurationErrorCode.E12_CONFIG_LINE_SCANNING_NATIVE_FAILURE)
def split_physical_lines(text: str) -> list[tuple[str, str, int, int]]:
    """Split text while retaining newline spellings and source offsets.

    :param text: Complete Unicode source.
    :returns: Tuples of content, newline, one-based line, and zero-based offset.

    .. note::
       CRLF is retained as one newline string with two code-point offsets.
    """
    result: list[tuple[str, str, int, int]] = []
    offset = 0
    for number, raw in enumerate(text.splitlines(keepends=True), 1):
        newline = ""
        if raw.endswith("\r\n"):
            newline = "\r\n"
        elif raw.endswith(("\r", "\n")):
            newline = raw[-1]
        content = raw[: len(raw) - len(newline)] if newline else raw
        result.append((content, newline, number, offset))
        offset += len(raw)
    return result


@guard_failure(LclConfigError, ConfigurationErrorCode.E12_CONFIG_LINE_SCANNING_NATIVE_FAILURE)
def mask_physical_line(
    content: str, *, offset: int = 0, comments: list[tuple[int, int]] | None = None
) -> tuple[str, bool]:
    """Mask comments and a final outside-literal continuation marker.

    :param content: One physical line without its newline.
    :param offset: Code-point offset of this line in its document.
    :param comments: Optional destination for the comment range without its separator.
    :returns: Same-length masked content and whether it continues.

    .. note::
       Only a marker outside quoted content and before a comment is significant.
    """
    comment = comment_offset(content)
    boundary = len(content) if comment is None else comment
    code = content[:boundary]
    trimmed = code.rstrip(" \t\f")
    marker = bool(trimmed) and trimmed.endswith("\\")
    chars = list(content)
    if marker:
        chars[len(trimmed) - 1] = " "
    if comment is not None:
        if comments is not None:
            comments.append((offset + comment, offset + len(content.rstrip(CONFIG_LINE_BREAKS))))
        chars[comment:] = " " * (len(chars) - comment)
    return "".join(chars), marker


def mask_config_markers(text: str, origin: SourceOrigin) -> tuple[str, list[tuple[int, int]]]:
    """Use the strict declaration mask and preserve original comment ranges.

    :param text: Original configuration document.
    :param origin: Identity used in strict continuation errors.
    :returns: Same-width token input and half-open offsets of physical comments.
    :raises LclConfigSyntaxError: If a continuation is empty or changes style.
    """
    chars = list(text)
    comments: list[tuple[int, int]] = []
    for declaration in scan_logical_lines(text, origin, comments=comments):
        line = declaration.text
        start = declaration.start.offset
        chars[start : start + len(line)] = mask_declaration_marker(line)
    for start, end in comments:
        # Standalone comments have no declaration. Restore any separator
        # consumed by the strict mask at the end of a physical comment.
        chars[start:end] = " " * (end - start)
        chars[end : end + 1] = text[end : end + 1]
    return "".join(chars), comments


def mask_declaration_marker(line: str) -> str:
    """Blank only the leading definition or directive marker for expression lexing.

    :param line: Nonempty logical declaration with comments already masked.
    :returns: Same-width text with any configuration-only punctuation hidden.
    """
    if starts_definition(line, nested=True):
        marker = len(line.partition(":")[0].rstrip(" \t\f")) - 1
    elif line.split(maxsplit=1)[0] in ("using?", "import?"):
        marker = line.index("?")
    else:
        return line
    return line[:marker] + " " + line[marker + 1 :]


@guard_failure(LclConfigError, ConfigurationErrorCode.E12_CONFIG_LINE_SCANNING_NATIVE_FAILURE)
def comment_offset(content: str) -> int | None:
    """Locate the first comment marker outside a quoted literal.

    :param content: Physical line content.
    :returns: Comment offset or ``None`` when no outside marker exists.

    .. note::
       Complete literal parsing remains the responsibility of the core lexer.
    """
    if "#" not in content:
        return None
    index = 0
    while index < len(content):
        char = content[index]
        if char == "#":
            return index
        if char in "'\"rRbBfF":
            try:
                literal = scan_literal(content, index)
            except InternalLiteralScanError:
                # Report malformed literals with their original expression coordinates.
                return None
            if literal is not None:
                index = literal.end
                continue
        index += 1
    return None

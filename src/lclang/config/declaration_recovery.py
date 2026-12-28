"""Recover configuration boundaries using the existing declaration and expression grammars.

Defines ``iter_editor_lines``, ``should_restart``, ``find_recovery_end``,
``get_assignment_target``, ``get_editor_span`` and ``is_directive``.
"""

from collections.abc import Iterator
from dataclasses import replace
from typing import cast

from lclang.config.definition_continuation import starts_definition
from lclang.config.logical_line import (
    CONFIG_LINE_BREAKS,
    ConfigSourceIndex,
    LogicalLine,
    collect_declaration,
    mask_physical_line,
    split_physical_lines,
)
from lclang.config.source_coordinate import physical_end
from lclang.error import ConfigurationErrorCode, LclConfigSyntaxError, LclError
from lclang.error.verbose_diagnostic import internal_masked_scope
from lclang.lang.common.source_location import SourceOrigin, SourceSnapshot, SourceSpan
from lclang.lang.engine.lexer import TokenKind, scan_tokens
from lclang.lang.engine.parser.pratt_parser import parse_tokens


def is_directive(text: str) -> bool:
    """Recognize a file directive or version header on a physical line.

    :param text: Original or comment-masked line.
    :returns: Whether the line begins a separate source or version declaration.
    """
    stripped = text.lstrip()
    parts = stripped.split(maxsplit=1)
    return stripped.partition(":")[0].rstrip() == "__LCL_VERSION__" or (
        len(parts) == 2
        and parts[0] in ("using", "using?", "import", "import?")
        and parts[1].lstrip("fFrR").startswith(("'", '"'))
    )


def should_restart(pieces: list[str], following: str, closers: list[TokenKind]) -> bool:
    """Check whether a new header is impossible in the pending expression.

    :param pieces: Current physical fragments, with markers and comments masked.
    :param following: Next physical line before masking.
    :param closers: Expected closing tokens for the current expression.
    :returns: Whether the editor can stop before the next line.

    Probe the existing parser only through the next colon. Supply a temporary
    body and closers so that slices, dictionary entries and control forms can
    finish. Discard the tree and never inspect the following value.
    """
    if is_directive(following):
        return True
    if not starts_definition(following):
        return False
    if closers and closers[-1] is TokenKind.RBRACE and pieces[-1].rstrip().endswith(("{", ",")):
        return False
    probe = "".join(pieces).partition(":")[2] + following.partition(":")[0] + ":"
    try:
        parse_tokens(scan_tokens(probe + " 0" + "".join(reversed(closers))))
    except LclError as error:
        return error.span is not None and error.span.start.offset < len(probe)
    return False


def get_assignment_target(text: str) -> str | None:
    """Find a valid binding or dotted prefix without reading its value.

    :param text: Logical declaration with comments and continuation markers masked.
    :returns: Unmasked qualified name, an unfinished field prefix, or None.
    """
    name, separator, _ = text.partition(":")
    name = name.strip()
    if not separator and name.endswith(".") and starts_definition(name[:-1] + ":"):
        return name
    if starts_definition(name + ":"):
        return name.removesuffix("!")
    return None


def get_editor_span(line: LogicalLine, source: ConfigSourceIndex) -> SourceSpan:
    """Separate the last cursor of a declaration from the first of the next one.

    :param line: Strict logical declaration with its physical line terminator.
    :param source: Complete editor text and positions.
    :returns: Declaration extent excluding only the final physical separator.
    """
    end = line.span.end.offset
    if source.text[end - 1] in CONFIG_LINE_BREAKS:
        end -= 2 if source.text[end - 2 : end] == "\r\n" else 1
    return replace(line.span, end=source.get_position_at(end))


def find_recovery_end(error: LclConfigSyntaxError, masks: list[tuple[str, bool]]) -> int:
    """Skip the damaged tail of a broken continuation without cascading errors.

    :param error: Original continuation failure with its physical location.
    :param masks: Masked physical lines and explicit continuation flags.
    :returns: Next unread physical index, or the physical line count.
    """
    if error.code == ConfigurationErrorCode.E12_CONTINUED_DEFINITION_REQUIRES_ANOTHER_PHYSICAL_LINE:
        return len(masks)
    index = cast(SourceSpan, error.span).start.line
    while index < len(masks):
        text = masks[index][0]
        if (
            is_directive(text)
            or starts_definition(text)
            or (text.rstrip().endswith(".") and get_assignment_target(text))
        ):
            break
        index += 1
    return index


def iter_editor_lines(
    source: ConfigSourceIndex, origin: SourceOrigin, comments: list[tuple[int, int]]
) -> Iterator[tuple[LogicalLine, LclConfigSyntaxError | None]]:
    """Read strict declarations and resume after a failed continuation.

    :param source: Original document with configuration line boundaries.
    :param origin: Shared identity for all declarations.
    :param comments: Destination for physical comment ranges, including standalone comments.
    :returns: Logical lines paired with any error that prevented strict scanning.
    """
    physical = split_physical_lines(source.text)
    masks = [
        mask_physical_line(content, offset=offset, comments=comments)
        for content, _, _, offset in physical
    ]
    snapshot = SourceSnapshot(source.text, source.get_position_at(0))
    index = 0
    while index < len(physical):
        masked, marker = masks[index]
        if not masked.strip():
            index += 1
            continue
        with internal_masked_scope(masked.partition(":")[0].rstrip().endswith("!")):
            try:
                line, index = collect_declaration(
                    physical, index, masked, marker, origin, snapshot, restart=should_restart
                )
            except LclConfigSyntaxError as error:
                first = index
                index = find_recovery_end(error, masks)
                text = "".join(masks[i][0] + physical[i][1] for i in range(first, index))
                start = source.get_position_at(physical[first][3])
                end = physical_end(physical[index - 1])
                span = SourceSpan(origin, start, end, snapshot=snapshot)
                yield LogicalLine(text, start, span, True), error
            else:
                yield line, None

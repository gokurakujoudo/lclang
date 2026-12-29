"""Unit tests mirroring :mod:`lclang.config.logical_line`."""

import pytest

from lclang.config import parse_config, parse_config_tolerant
from lclang.config.logical_line import (
    comment_offset,
    mask_physical_line,
    scan_logical_lines,
    split_physical_lines,
)
from lclang.config.source_coordinate import advance_position, physical_end
from lclang.error import LclConfigSyntaxError
from lclang.lang.common.identifiers import SourceName
from lclang.lang.common.source_location import SourceOrigin, SourcePosition


def test_physical_helpers_cover_newlines_quotes_comments_and_markers() -> None:
    """Physical scanning remains exact across all accepted newline spellings."""
    assert split_physical_lines("text") == [("text", "", 1, 0)]
    assert [item[1] for item in split_physical_lines("a\rb\r\nc\n")] == ["\r", "\r\n", "\n"]
    assert mask_physical_line("value: '# not comment' # yes")[0].endswith("      ")
    assert mask_physical_line("value: 1 \\ # yes")[1]
    assert not mask_physical_line("value: '\\\\'")[1]
    assert comment_offset('value: "escaped \\" # text" # yes') is not None
    assert comment_offset("value: '''# text'''") is None
    start = SourcePosition(3, 4, 10)
    assert advance_position(start, "a\r\nb\rc\nd") == SourcePosition(6, 2, 18)


def test_empty_document_starts_and_ends_at_the_initial_position() -> None:
    """An empty buffer has a cursor position and no physical lines or declarations."""
    assert split_physical_lines("") == []
    assert parse_config("").declarations == ()
    assert parse_config_tolerant("").source.get_position_at(0) == SourcePosition(1, 1, 0)


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("x: 1", SourcePosition(1, 1, 0), SourcePosition(1, 5, 4)),
        ("x: 1\n", SourcePosition(1, 1, 0), SourcePosition(2, 1, 5)),
        ("x: 1\r\n", SourcePosition(1, 1, 0), SourcePosition(2, 1, 6)),
        ('# 🚉\r\nx: "雪"', SourcePosition(2, 1, 5), SourcePosition(2, 7, 11)),
    ],
)
def test_final_physical_line_sets_the_definition_span(
    text: str, start: SourcePosition, end: SourcePosition
) -> None:
    """Count Unicode code points and include both CRLF characters in the exclusive offset."""
    assert physical_end(split_physical_lines(text)[-1]) == end
    (definition,) = parse_config(text).declarations
    assert definition.span.start == start and definition.span.end == end


@pytest.mark.parametrize("declaration", ["__bad: 2", 'import "child.lclcfg" as __bad'])
def test_reserved_names_use_the_owning_declaration_span(declaration: str) -> None:
    """The same reserved spelling identifies the entire definition or import line."""
    text = f"# 🚉\r\n  {declaration}\r\n"
    with pytest.raises(LclConfigSyntaxError) as caught:
        parse_config(text, source_name="draft")
    assert caught.value.code == "LCL313482"
    span = caught.value.span
    assert span is not None and span.origin.name == "draft"
    assert span.start == SourcePosition(2, 1, 5)
    assert span.end == SourcePosition(3, 1, len(text))


def test_logical_line_rainy_continuations_are_structured() -> None:
    """Missing and empty physical fragments cannot masquerade as continuation."""
    origin = SourceOrigin(SourceName("lines"))
    with pytest.raises(LclConfigSyntaxError, match="another physical"):
        tuple(scan_logical_lines("value: 1 \\", origin))
    with pytest.raises(LclConfigSyntaxError, match="blank or comment"):
        tuple(scan_logical_lines("value: 1 \\\n# only comment\n", origin))

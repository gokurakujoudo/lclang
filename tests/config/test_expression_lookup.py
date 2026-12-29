"""Compare type queries to a direct scan for every source position."""

from dataclasses import replace

from lclang.config import ConfigSources, analyze_config
from lclang.lang import SourceSpan
from lclang.lang.analysis import AnalysisResult, TypedExpression, analyze_expression
from lclang.lang.types import TypeDescriptor


def check_positions(result: AnalysisResult) -> None:
    """Match the shortest containing range and preserve ties in result order."""
    for document in result.documents:
        owner = document.document_id
        source = document.syntax.source
        for offset in range(len(source.text) + 1):
            expected = min(
                (
                    item
                    for item in result.expression_types
                    if item.document_id == owner
                    and item.span.start.offset <= offset < item.span.end.offset
                ),
                key=lambda item: item.span.end.offset - item.span.start.offset,
                default=None,
            )
            value = result.get_type_at(source.get_position_at(offset), document_id=owner)
            assert value is (expected.type if expected else None)


def test_query_matches_linear_scan_for_nested_expressions_and_repeated_documents() -> None:
    """Check equal starts, inner gaps, Unicode, blank lines and separate file instances."""
    sources = ConfigSources()
    sources.define_source("part.lclcfg", '名字: "花🌳"\n\nsize: len(名字) + 2 * 3\n')
    text = (
        'import "part.lclcfg" as first\nimport "part.lclcfg" as second\n'
        "value: [first.size, second.size][0] + 1\n"
    )
    result = analyze_config(text, source_path="main.lclcfg", sources=sources)
    assert not result.diagnostics and len(result.documents) == 3
    check_positions(result)
    check_positions(analyze_expression("  ((1 + 2) * 3) + 4  "))


def test_expression_and_config_signature_help_share_one_revision() -> None:
    """A stored result keeps its signature when another analysis follows it."""
    text = "calendars.ALL_WEEKDAYS.shift_bd("
    result = analyze_expression(text)
    other = analyze_config("day: " + text)
    expected = result.get_signature_at(result.documents[0].syntax.document.span.end)
    assert (
        expected and other.get_signature_at(other.documents[0].syntax.document.span.end) == expected
    )
    analyze_config("day: 1")
    assert result.get_signature_at(result.documents[0].syntax.document.span.end) == expected


def test_overlaps_equal_lengths_and_empty_ranges_keep_input_order() -> None:
    """Check a manually constructed result with crossings outside normal AST nesting."""
    original = analyze_expression("1234567890")
    source = original.documents[0].syntax
    at = source.source.get_position_at
    ranges = ((2, 6), (0, 4), (0, 8), (3, 3), (0, 4), (7, 10))
    items = tuple(
        TypedExpression(
            0, SourceSpan(source.origin, at(start), at(end)), TypeDescriptor("named", name=f"T{i}")
        )
        for i, (start, end) in enumerate(ranges)
    )
    check_positions(replace(original, expression_types=items))

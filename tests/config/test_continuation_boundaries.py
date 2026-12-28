"""Definition boundaries, diagnostics and compatibility for multiline configurations."""

import pytest

from lclang.config import ConfigDefinition, parse_config
from lclang.error import LclConfigSyntaxError, LclConfigVersionError
from lclang.lang import to_source
from lclang.lang.common.source_location import SourcePosition


@pytest.mark.parametrize(
    ("first", "second", "point"),
    [
        ("total: base +", "    fee + \\ # tax", "\\"),
        ("total: base + \\", "    fee + # tax", "+"),
        ("total: [", "    fee, \\", "\\"),
        ("total: [ \\", "    fee,", ","),
    ],
)
def test_style_switch_reports_second_break(first: str, second: str, point: str) -> None:
    """Report the switch at the marker or the end of the code before the comment."""
    text = f"{first}\r\n{second}\r\n    tax" + ("]" if "[" in first else "")
    with pytest.raises(LclConfigSyntaxError, match="cannot mix") as failure:
        parse_config(text)
    error = failure.value
    assert error.code == "LCL312482"
    assert error.span is not None and error.span.snapshot is not None
    assert error.span.snapshot.text == text
    assert error.span.start.line == 2
    assert error.span.start.column == second.index(point) + 1


@pytest.mark.parametrize("head", ["v: (", "v: 1 + # price", "v: 1 + \\"])
@pytest.mark.parametrize("gap", ["", "  \t", "   # only a comment"])
def test_empty_continuation_points_to_gap(head: str, gap: str) -> None:
    """A continuation requires code on the very next physical line."""
    text = f"{head}\r\n{gap}\r\n2"
    with pytest.raises(LclConfigSyntaxError, match="blank or comment") as failure:
        parse_config(text)
    assert failure.value.code == "LCL312491"
    assert failure.value.span is not None
    assert failure.value.span.start == SourcePosition(2, 1, len(head) + 2)


@pytest.mark.parametrize("name", ["tax", "  service.rate", "配额.上限", "api.token!"])
def test_new_definition_takes_priority_without_exposing_its_value(name: str) -> None:
    """Recognize the next binding even if its own expression spans several lines."""
    source = f'total: 1 +\r\n{name}: ["private value",\r\n2]'
    with pytest.raises(LclConfigSyntaxError) as failure:
        parse_config(source)
    assert failure.value.code == "LCL121491"
    assert failure.value.span is not None
    assert failure.value.span.start == SourcePosition(1, 11, 10)
    assert "private value" not in str(failure.value)


def test_ambiguous_with_body_needs_grouping_or_explicit_continuation() -> None:
    """A new definition wins only outside open delimiters and explicit joins."""
    with pytest.raises(LclConfigSyntaxError) as failure:
        parse_config("result: with db.\n    transaction: 9")
    assert failure.value.code == "LCL121431"
    assert failure.value.span is not None and failure.value.span.start.line == 1
    for text in ("(with db.\ntransaction: 9)", "with db. \\\ntransaction: 9"):
        (result,) = parse_config("result: " + text).declarations
        assert isinstance(result, ConfigDefinition)
        assert to_source(result.expression) == "with db.transaction: 9"


def test_complete_tokens_do_not_absorb_an_indented_definition() -> None:
    """Top-level tuple commas, decimal points and keyword suffixes can end values."""
    document = parse_config("pair: 1,\n  rate: 1.\nname: sign_in\nnext: 2")
    assert [
        to_source(d.expression) for d in document.declarations if isinstance(d, ConfigDefinition)
    ] == ["(1,)", "1.0", "sign_in", "2"]


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("v: 1 +", "LCL121491"),
        ("v: (1", "LCL121414"),
        ("v: [1,\n2)\n# end", "LCL121414"),
        ("v: 'open[#\n# end", "LCL112423"),
        ("v: 1 + \\", "LCL312481"),
        ("v: 1\n+ 2", "LCL311481"),
    ],
)
def test_invalid_endings_keep_specific_diagnostics(text: str, code: str) -> None:
    """Keep expression failures distinct from a dangling explicit marker."""
    with pytest.raises(LclConfigSyntaxError) as failure:
        parse_config(text)
    assert failure.value.code == code


def test_only_definition_values_can_continue_implicitly() -> None:
    """An opening parenthesis cannot extend file declarations or metadata."""
    with pytest.raises(LclConfigVersionError):
        parse_config("__LCL_VERSION__: (\n1)")
    for keyword, suffix in (
        ("using", ""),
        ("using?", ""),
        ("import", " as x"),
        ("import?", " as x"),
    ):
        with pytest.raises(LclConfigSyntaxError):
            parse_config(f'{keyword} (\n"part.lclcfg"){suffix}')


def test_comment_inside_nested_string_is_literal_text() -> None:
    """An f-string field can reuse the outer quotes around a key containing a hash."""
    source = 'value: f"{settings["#name"]}" + # suffix\n    "tail"'
    (value,) = parse_config(source).declarations
    assert isinstance(value, ConfigDefinition)
    assert "#name" in to_source(value.expression)
    assert value.expression.span.end.line == 2


def test_incomplete_sum_precedes_later_continuation_errors() -> None:
    """Diagnose the first definition before scanning an invalid subsequent one."""
    with pytest.raises(LclConfigSyntaxError) as failure:
        parse_config("total: 1 +\nnext: [\n\n2]")
    assert failure.value.code == "LCL121491"
    assert failure.value.span is not None and failure.value.span.start.line == 1


def test_unclosed_display_does_not_disclose_a_masked_definition() -> None:
    """A masked binding cannot serve as a dictionary item or other expression."""
    with pytest.raises(LclConfigSyntaxError) as failure:
        parse_config('values: [1,\nservice.token!: "private value"\n]')
    assert "private value" not in str(failure.value)
    assert failure.value.span is not None and failure.value.span.start.line == 1


def test_mixed_style_failure_respects_the_definition_mask() -> None:
    """A marker in a masked definition must not expose the line's payload."""
    with pytest.raises(LclConfigSyntaxError) as failure:
        parse_config('api.key!: (\n    "private value" \\\n)')
    assert failure.value.code == "LCL312482"
    assert failure.value.masked
    assert "private value" not in str(failure.value)

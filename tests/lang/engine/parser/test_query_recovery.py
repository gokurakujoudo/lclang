"""Keep argument labels out of name resolution while a call is unfinished."""

import pytest

from lclang.lang import parse_expression_tolerant
from lclang.lang.engine.parser.tolerant_parse_result import get_expression_fragments


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("calc(val=1, ", ["calc", "1"]),
        ("calc(val=val, ", ["calc", "val"]),
        ("prices.require(required=TaskState.SUCCESS, ", ["prices.require", "TaskState.SUCCESS"]),
        ("outer(calc(val=val),other, ", ["outer", "calc(val=val)", "other"]),
        ('f"{calc(val=val, ', ["calc", "val"]),
    ),
)
def test_keyword_labels_are_not_recovered_as_references(text: str, expected: list[str]) -> None:
    """Keep the complete callee and each value at its original range."""
    parsed = parse_expression_tolerant(text)
    roots = get_expression_fragments(parsed)
    assert [text[n.span.start.offset : n.span.end.offset] for n in roots] == expected
    if expected[-1] == "val":
        assert roots[-1].span.start.offset == text.rindex("val")
    context = parsed.get_context_at(parsed.source.get_position_at(len(text)))
    assert context is not None and context.argument_index == len(expected) - 1

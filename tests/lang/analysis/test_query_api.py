"""Use semantic cursor queries through the public expression result."""

import pytest

from lclang.error import LclValidationError
from lclang.lang import SourcePosition, parse_expression_tolerant
from lclang.lang.analysis import AnalysisContext, Completion, SignatureHelp, analyze_expression
from lclang.lang.types import TypeEnvironment


def test_nested_signature_and_replacement_keep_the_parsed_revision() -> None:
    """The inner method controls keyword suggestions even without the final closer."""
    syntax = parse_expression_tolerant("len([calendars.ALL_WEEKDAYS.shift_bd(", revision="draft")
    result = analyze_expression(syntax)
    cursor = syntax.document.span.end
    context = result.get_context_at(cursor)
    assert isinstance(context, AnalysisContext)
    assert context.expected_type and context.expected_type.name == "date"
    help_info = result.get_signature_at(cursor)
    assert isinstance(help_info, SignatureHelp) and help_info == context.signature
    assert help_info.active_signature == help_info.argument_index == 0
    completions = result.get_completions_at(cursor)
    keywords = [entry for entry in completions if entry.kind == "keyword"]
    assert [item.insert_text for item in keywords] == ["d=", "n="]
    assert all(
        isinstance(entry, Completion) and entry.replacement_span.snapshot is None
        for entry in keywords
    )
    assert result.documents[0].syntax is syntax


def test_host_can_locate_the_exact_string_argument_inside_a_call() -> None:
    """Expose the physical arguments for a host that supplies its own navigation."""
    text = 'dep.task("publish_prices")'
    result = analyze_expression(text)
    cursor = result.documents[0].syntax.source.get_position_at(text.index("prices"))
    context = result.get_context_at(cursor)
    assert context is not None
    callee = context.syntax.callee_span
    assert callee and text[callee.start.offset : callee.end.offset] == "dep.task"
    (argument,) = context.syntax.argument_spans
    assert text[argument.start.offset : argument.end.offset] == '"publish_prices"'


def test_comment_queries_are_empty_and_coordinates_always_checked() -> None:
    """Invalid positions remain errors even when no semantic entry covers a range."""
    syntax = parse_expression_tolerant("1 # comment")
    result = analyze_expression(syntax)
    point = syntax.source.get_position_at(6)
    assert result.get_context_at(point) is None
    assert result.get_signature_at(point) is None
    assert result.get_completions_at(point) == ()
    for query in (result.get_context_at, result.get_signature_at, result.get_completions_at):
        with pytest.raises(LclValidationError):
            query(point, document_id=True)
        with pytest.raises(LclValidationError):
            query(SourcePosition(1, 3, 0))


def test_member_suggestions_are_not_shared_between_revisions() -> None:
    """A frozen result stays independent when the host registers another name."""
    environment = TypeEnvironment()
    environment.define_variable("book", str)
    syntax = parse_expression_tolerant("bo")
    first = analyze_expression(syntax, environment=environment.freeze())
    environment.define_variable("bonus", int)
    second = analyze_expression(syntax, environment=environment.freeze())
    cursor = syntax.document.span.end
    assert [s.label for s in first.get_completions_at(cursor) if s.kind == "variable"] == ["book"]
    assert [s.label for s in second.get_completions_at(cursor) if s.kind == "variable"] == [
        "book",
        "bonus",
    ]

"""Cursor queries follow the original tokens at the active expression level."""

import pytest

from lclang.lang import SourceSpan, SyntaxContext, SyntaxNode, parse_expression_tolerant
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT
from lclang.lang.engine.parser.tolerant_parse_result import build_parse_result, get_source_tokens


def find_context(marked: str) -> SyntaxContext:
    """Remove the cursor marker and query the original code-point position."""
    text = marked.replace("¦", "")
    result = parse_expression_tolerant(text)
    context = result.get_context_at(result.source.get_position_at(marked.index("¦")))
    assert context is not None
    return context


def read_span(marked: str, span: SourceSpan | None) -> str:
    """Slice the marker-free document at the supplied range."""
    assert span is not None
    return marked.replace("¦", "")[span.start.offset : span.end.offset]


@pytest.mark.parametrize(
    ("marked", "receiver", "prefix", "replacement"),
    (
        ("prices.¦", "prices", "", ""),
        ("prices.¦require", "prices", "", "require"),
        ("prices.re¦quire", "prices", "re", "require"),
        ("prices.req¦", "prices", "req", "req"),
        ("x + (prices | backup)?.re¦", "(prices | backup)", "re", "re"),
        ("table[key].task(1)[2]?.¦", "table[key].task(1)[2]", "", ""),
        ('f"{prices.¦}"', "prices", "", ""),
        ('f"{prices.¦', "prices", "", ""),
        ('f"""😀\r\n{f"{状态.有效¦}"}"""', "状态", "有效", "有效"),
        ('f"{x:{fmt.wi¦dth}}"', "fmt", "wi", "width"),
    ),
)
def test_member_replacement_never_includes_the_receiver(
    marked: str, receiver: str, prefix: str, replacement: str
) -> None:
    """Compute the prefix and replacement against the exact source at the cursor."""
    context = find_context(marked)
    assert read_span(marked, context.receiver_span) == receiver
    assert context.member_prefix == prefix
    assert read_span(marked, context.replacement_span) == replacement
    assert context.assignment_target is None


def test_unfinished_member_in_nested_call() -> None:
    """Keep the outer method and unfinished enum member together."""
    text = 'dep.task("prices").require(TaskState.¦'
    context = find_context(text)
    assert context.node.kind == "incomplete_member_access"
    assert context.node.expected == ("identifier",)
    assert context.parents[0].kind == "incomplete_call"
    assert read_span(text, context.callee_span) == 'dep.task("prices").require'
    assert read_span(text, context.call_span) == text[:-1]
    assert read_span(text, context.receiver_span) == "TaskState"
    assert context.argument_index == 0 and context.keyword_name is None
    assert [read_span(text, span) for span in context.argument_spans] == ["TaskState."]
    assert context.member_prefix == "" and context.replacement_span.start.offset == len(text) - 1


def test_nested_arguments_exclude_commas_in_calls_displays_and_strings() -> None:
    """Count separators at the innermost enclosing call level only."""
    text = 'outer(inner("a,b", [1, 2]), day=ca¦l, limit=3)'
    context = find_context(text)
    assert read_span(text, context.callee_span) == "outer"
    assert context.member_prefix is None and context.receiver_span is None
    assert context.keyword_name == "day" and context.argument_index == 1
    assert context.supplied_keywords == ("day", "limit")
    assert [read_span(text, span) for span in context.argument_spans] == [
        'inner("a,b", [1, 2])',
        "day=cal",
        "limit=3",
    ]
    assert read_span(text, context.replacement_span) == "cal"
    assert read_span(text, context.call_span) == text.replace("¦", "")
    inner = 'outer(inner("a,b", [1, ¦2]), day=cal, limit=3)'
    context = find_context(inner)
    assert read_span(inner, context.callee_span) == "inner"
    assert context.argument_index == 1 and context.supplied_keywords == ()
    assert context.keyword_name is None
    assert find_context("outer(inner(x)¦)").argument_index == 0
    assert find_context("outer(inner(x))¦").argument_index is None


@pytest.mark.parametrize(
    ("marked", "callee", "slot", "keyword"),
    (
        ("calculate(¦", "calculate", 0, None),
        ("calculate(a, ¦", "calculate", 1, None),
        ("calculate(day=¦", "calculate", 0, "day"),
        ("calculate(a, # next\r\n d=¦", "calculate", 1, "d"),
        ("obj.fn((x + y), [1, 2], when=¦", "obj.fn", 2, "when"),
        ('f"{fn(kw=TaskState.¦', "fn", 0, "kw"),
        ('wrap(f"{obj.¦}")', "wrap", 0, None),
        ('outer(f"{fn(one, two¦)}")', "fn", 1, None),
    ),
)
def test_active_parameter_in_partial_or_nested_input(
    marked: str, callee: str, slot: int, keyword: str | None
) -> None:
    """Recover the argument slot even before its expression is present."""
    context = find_context(marked)
    assert read_span(marked, context.callee_span) == callee
    assert context.argument_index == slot and context.keyword_name == keyword


def test_business_string_range_and_comment_query() -> None:
    """Expose string argument ranges to the host and suppress comment completions."""
    marked = 'dep.task("publish_pri¦ces")'
    context = find_context(marked)
    assert read_span(marked, context.callee_span) == "dep.task"
    assert read_span(marked, context.argument_spans[0]) == '"publish_prices"'
    source = "prices # comment\r\n+ positions"
    result = parse_expression_tolerant(source)
    for offset in (source.index("#"), source.index("comment"), source.index("\r")):
        assert result.get_context_at(result.source.get_position_at(offset)) is None
    assert result.get_context_at(result.source.get_position_at(source.index("+"))) is not None


def test_config_adapter_can_scope_the_active_call_to_one_declaration() -> None:
    """Isolate a nested expression from a preceding unfinished declaration."""
    parsed = parse_expression_tolerant("bad(\nsecond(day=")
    span = SourceSpan(parsed.origin, parsed.tokens[2].span.start, parsed.document.span.end)
    declaration = SyntaxNode("definition", span)
    document = SyntaxNode("config", parsed.document.span, (declaration,))
    combined = build_parse_result(
        "config",
        get_source_tokens(parsed),
        document,
        (),
        parsed.diagnostics,
        assignments=((span, "tasks.nav.day"),),
    )
    context = combined.get_context_at(span.end)
    assert context and context.assignment_target == "tasks.nav.day"
    assert context.call_span and context.call_span.start == span.start
    assert context.keyword_name == "day" and context.parents == (document,)


def test_valid_sibling_fields_do_not_use_the_repair_budget() -> None:
    """Visit fields in a complete nested string after many unrelated fields."""
    text = 'f"' + "{a}" * (RECOVERY_LIMIT + 1) + '{f"{obj.na¦me}"}"'
    context = find_context(text)
    assert read_span(text, context.receiver_span) == "obj"
    assert context.member_prefix == "na"

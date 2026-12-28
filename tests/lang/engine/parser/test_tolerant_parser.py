"""Editor recovery preserves strict syntax, source ranges and complete subexpressions."""

from dataclasses import FrozenInstanceError, replace
from typing import Any, cast
from unittest.mock import patch

import pytest

from lclang.error import LanguageErrorCode, LclSyntaxError, LclValidationError
from lclang.lang import (
    SourceIndex,
    SourceName,
    SourceOrigin,
    SourcePosition,
    SyntaxNode,
    TolerantParseResult,
    parse_expression,
    parse_expression_tolerant,
    to_source,
)
from lclang.lang.ast import LclAstNode
from lclang.lang.engine.lexer.source_tokens import scan_source_tokens
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT
from lclang.lang.engine.parser.tolerant_parse_result import (
    get_expression_fragments,
    get_source_tokens,
    get_strict_expression,
)
from lclang.lang.engine.parser.tolerant_parser import parse_expression_fragment


@pytest.mark.parametrize(
    "text",
    (
        "prices.req",
        "previous(calendars.ALL_WEEKDAYS, day=as_of_date)",
        '(name, day) -> ["python", name, f"{day}"]',
        "[item for item in items]",
        '服务("""😀\r\n# unchanged""", # before\n day=业务日)\r# end',
        'f"""{obj.call(x=1):{width}} {f"{obj.name}"}"""',
    ),
)
def test_complete_expression_reuses_strict_ast_and_source(text: str) -> None:
    """Keep executable trees private and preserve strict token and location semantics."""
    origin = SourceOrigin(SourceName("draft"))
    result = parse_expression_tolerant(text, origin=origin, revision="7")
    assert type(result) is TolerantParseResult
    assert result.kind == "expression" and result.revision == "7"
    assert result.origin == origin and result.source.text == text
    assert not result.diagnostics and not result.incomplete_nodes
    assert type(result.document) is SyntaxNode
    assert not isinstance(cast(object, result.document), LclAstNode)
    strict = parse_expression(text, origin=origin)
    assert result.document.span == strict.span
    assert get_strict_expression(result) == strict
    assert get_expression_fragments(result) == (strict,)
    lexical = scan_source_tokens(text, origin=origin, revision="7")
    assert result.tokens == lexical.tokens
    assert result.comments == lexical.comments and result.newlines == lexical.newlines
    assert get_source_tokens(result).field_tokens == lexical.field_tokens
    assert "LclAstNode" not in repr(result)
    with pytest.raises(FrozenInstanceError):
        cast(Any, result).revision = "8"


@pytest.mark.parametrize(
    ("text", "missing", "complete"),
    (
        ("", "missing_expression", []),
        ("prices.", "incomplete_member_access", ["prices"]),
        ("prices?.", "incomplete_member_access", ["prices"]),
        ("prices.require(", "incomplete_call", ["prices.require"]),
        ("prices.require(TaskState.", "incomplete_member_access", ["prices.require", "TaskState"]),
        ("calculate(a, ", "missing_expression", ["calculate", "a"]),
        ("calculate(day=", "missing_expression", ["calculate"]),
        ("a & (", "missing_delimiter", ["a"]),
        ("a + (x.)", "incomplete_member_access", ["a", "x"]),
        ("a & ((x.", "missing_delimiter", ["a", "x"]),
        ("[1, 2,", "missing_expression", ["1", "2"]),
        ("[1)", "missing_delimiter", ["1"]),
        ("foo(x,,y)", "error_expression", ["foo", "x", "y"]),
        ("day $ next", "invalid_token", ["day", "next"]),
        ("$ $", "invalid_token", []),
        ('f"{x$}"', "invalid_token", ["x"]),
        ('f"{x}" +', "missing_expression", ['f"{x}"']),
    ),
)
def test_local_recovery_never_exports_a_repaired_ast(
    text: str, missing: str, complete: list[str]
) -> None:
    """Match the strict failure and retain only complete semantic fragments."""
    with pytest.raises(LclSyntaxError) as raised:
        parse_expression(text)
    result = parse_expression_tolerant(text)
    assert get_strict_expression(result) is None
    assert missing in [item.kind for item in result.incomplete_nodes]
    assert [to_source(item) for item in get_expression_fragments(result)] == complete
    first = result.diagnostics[0]
    assert first.severity == "error" and first.code == raised.value.code
    assert first.span is not None and first.span == raised.value.span
    assert first.span.snapshot is None
    assert first.related_locations == raised.value.related_locations
    assert all(location.span.snapshot is None for location in first.related_locations)
    for item in result.incomplete_nodes:
        if item.kind in ("missing_delimiter", "missing_expression"):
            assert item.expected and item.span.start == item.span.end


def test_invalid_ranges_and_finite_recovery_budget() -> None:
    """Separate adjacent errors and stop inserting nodes after the fixed budget."""
    text = "a $ b ! c"
    result = parse_expression_tolerant(text)
    assert [d.span.start.offset for d in result.diagnostics if d.span] == [2, 6]
    assert [item.kind for item in result.document.children] == [
        "name",
        "invalid_token",
        "name",
        "invalid_token",
        "name",
    ]
    damaged = "$" * (RECOVERY_LIMIT * 2) + "\r\nend"
    result = parse_expression_tolerant(damaged)
    assert len(result.diagnostics) == RECOVERY_LIMIT
    last = result.diagnostics[-1].span
    assert last and last.end.offset == len(damaged)
    assert result.newlines[0].end.line == 2
    deep = parse_expression_tolerant("(" * (RECOVERY_LIMIT + 1))
    assert deep.document.kind == "error_expression" and len(deep.diagnostics) == 1
    assert not get_expression_fragments(deep)


def test_native_literal_conversion_failure_cannot_stall_the_scanner() -> None:
    """Advance past each character even if conversion failed before consumption."""
    with patch("lclang.lang.engine.lexer.token_scanner.scan_literal", side_effect=ValueError):
        result = parse_expression_tolerant("xx")
    assert [d.code for d in result.diagnostics] == [
        LanguageErrorCode.E11_TOKEN_SCANNING_NATIVE_FAILURE
    ] * 2
    assert [d.span.start.offset for d in result.diagnostics if d.span] == [0, 1]


def test_fragment_uses_document_offsets_and_masks_diagnostics() -> None:
    """Map an unfinished field to its owning file without exposing the masked text."""
    text = 'first: "😀"\r\nsecret: f"{customer.\r\nlast: 1'
    source = SourceIndex(text)
    start = source.get_position_at(text.index('f"'))
    result = parse_expression_fragment(
        'f"{customer.',
        source=source,
        origin=SourceOrigin(SourceName("tasks")),
        start=start,
        revision="v1",
        masked=True,
    )
    diagnostic = result.diagnostics[0]
    assert diagnostic.span and diagnostic.span.start == start
    assert diagnostic.related_locations[0].span.start.offset == text.index("{")
    assert "customer" not in repr(diagnostic) and "masked" in diagnostic.message
    assert get_source_tokens(result).field_tokens[0].span.start.offset == text.index("customer")
    assert result.source is source and result.revision == "v1"


def test_invalid_arguments_and_nodes_are_caller_errors() -> None:
    """Raise for invalid API inputs even while recovering malformed source."""
    wrong = cast(Any, 17)
    for key in ("revision", "version", "origin"):
        with pytest.raises(LclValidationError):
            parse_expression_tolerant("x", **{key: wrong})
    with pytest.raises(LclValidationError):
        parse_expression_tolerant(wrong)
    result = parse_expression_tolerant("x")
    with pytest.raises(LclValidationError):
        result.get_context_at(SourcePosition(1, 1, 1))
    with pytest.raises(LclValidationError):
        replace(result.document, kind="")
    with pytest.raises(LclValidationError):
        replace(result.document, span=wrong)
    with pytest.raises(LclValidationError):
        replace(result.document, expected=cast(Any, ["mutable"]))
    assert get_source_tokens(replace(result)).tokens == result.tokens


@pytest.mark.parametrize(
    "text",
    (
        'dep.task("prices").require(TaskState.SUCCESS, day=calc(d, offset=-2))',
        'f"""明细😀\r\n{outer(inner(name), kw=TaskState.SUCCESS):{width}}"""',
        '{"tasks": [1, 2, # note\r\n3], "name": "例子"}',
        "(name, day) -> [name, f'{day}']",
        "x + (fn(obj.attr, name=value))",
    ),
)
def test_every_typed_prefix_is_queryable(text: str) -> None:
    """Exercise each keystroke and check that synthetic repairs never escape."""
    for end in range(len(text) + 1):
        source = text[:end]
        result = parse_expression_tolerant(source)
        position = result.source.get_position_at(end)
        context = result.get_context_at(position)
        if context:
            assert context.replacement_span.start.offset <= end
            assert context.replacement_span.end.offset <= end
        assert bool(result.diagnostics) == (get_strict_expression(result) is None)
        for token in (*result.tokens, *get_source_tokens(result).field_tokens):
            assert source[token.span.start.offset : token.span.end.offset] == token.lexeme
        for fragment in get_expression_fragments(result):
            assert "missing" not in to_source(fragment)

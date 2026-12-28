"""Recovery boundaries and cursor isolation in unfinished configuration documents."""

from unittest.mock import Mock

import pytest

from lclang.config import ConfigDefinition, parse_config, parse_config_tolerant
from lclang.config.tolerant_parser import get_config_document, get_config_fragments
from lclang.error import LclConfigSyntaxError
from lclang.error.verbose_diagnostic import internal_verbose_scope
from lclang.lang import SyntaxContext, TolerantParseResult, to_source
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT


def get_bindings(result: TolerantParseResult) -> list[str]:
    """Read accepted names in their physical order."""
    return [
        d.name for d in get_config_document(result).declarations if isinstance(d, ConfigDefinition)
    ]


def get_context(result: TolerantParseResult, offset: int) -> SyntaxContext:
    """Look up an active cursor outside a comment."""
    context = result.get_context_at(result.source.get_position_at(offset))
    assert context is not None
    return context


@pytest.mark.parametrize("newline", ["\r\n", "\n", "\r"])
def test_broken_list_does_not_consume_following_definitions(newline: str) -> None:
    """Recover valid later declarations and the earlier list elements independently."""
    text = newline.join(
        (
            "first: [1, 2,",
            "second: unknown_function(123)",
            "third: 10",
            "fourth: missing_name + 1",
        )
    )
    result = parse_config_tolerant(text)
    assert len(result.document.children) == 4
    assert get_bindings(result) == ["second", "third", "fourth"]
    assert [d.ordinal for d in get_config_document(result).declarations] == [0, 1, 2]
    (error,) = result.diagnostics
    assert error.span and error.span.start.offset == text.index(newline)
    assert error.related_locations[0].span.start.offset == text.index("[")
    assert "missing_delimiter" in [n.kind for n in result.incomplete_nodes]
    (partial,) = get_config_fragments(result)
    assert partial.name == "first" and not partial.masked
    assert partial.span.end.offset == text.index("second")
    assert [to_source(item) for item in partial.fragments] == ["1", "2"]
    for name in ("second", "third", "fourth"):
        at = get_context(result, text.index(name))
        assert at.assignment_target == name and at.call_span is None


@pytest.mark.parametrize(
    "expression",
    (
        "{\n key: 1,\n nested: call(3),\n}",
        "(with db.\ntransaction: 9)",
        "with db. \\\ntransaction: 9",
        "(try: x except errors.\nFailure: recover())",
        "(try: x except Failure as\nerr: recover(err))",
        "arr[\nstart:stop\n]",
        "({\n name: 42\n},)",
    ),
)
def test_colons_allowed_by_the_grammar_remain_inside_the_expression(expression: str) -> None:
    """A valid nested header can be an expression even at column one."""
    text = "a: " + expression + "\nb: 2"
    strict = parse_config(text)
    result = parse_config_tolerant(text)
    assert not result.diagnostics
    assert get_config_document(result) == strict and get_bindings(result) == ["a", "b"]
    assert get_context(result, text.index("\n") + 1).assignment_target == "a"


@pytest.mark.parametrize(
    "first",
    (
        "x: (with db.\ntransaction: 9",
        "x: (try: read() except errors.\nBusy: 3",
        "x: {\nkey: 1",
        "x: arr[\nstart:stop",
    ),
)
def test_unclosed_form_keeps_its_body_but_releases_next_definition(first: str) -> None:
    """Detect a true header after a valid inner colon with a missing outer closer."""
    text = first + "\nnext: 3"
    result = parse_config_tolerant(text)
    assert len(result.document.children) == 2 and get_bindings(result) == ["next"]
    assert get_context(result, text.index("\n") + 1).assignment_target == "x"
    assert len(result.diagnostics) == 1 and result.diagnostics[0].related_locations


@pytest.mark.parametrize(
    ("bad", "expected"),
    (
        ("v: [1,\n\n2]", "LCL312491"),
        ("v: [\n   # comment\n3]", "LCL312491"),
        ("v: [\n1, \\\n2]", "LCL312482"),
        ("v: [ \\\n1,\n2]", "LCL312482"),
        ("v: 1 + \\", "LCL312481"),
    ),
)
def test_continuation_failures_keep_strict_codes_and_physical_ranges(
    bad: str, expected: str
) -> None:
    """Report the original style or gap error once before resuming the next declaration."""
    text = bad if expected == "LCL312481" else bad + "\nnext: 4"
    with pytest.raises(LclConfigSyntaxError) as failure:
        parse_config(text)
    result = parse_config_tolerant(text)
    (error,) = result.diagnostics
    assert error.code == expected and error.span == failure.value.span
    assert error.span and error.span.snapshot is None
    assert get_bindings(result) == ([] if expected == "LCL312481" else ["next"])
    assert len(result.comments) == text.count("#")


def test_multiple_failures_and_masked_definitions_are_kept_apart() -> None:
    """Preserve damaged owners without exposing private values in diagnostics or traces."""
    text = "\n".join(
        (
            "first: bad(",
            'api.key!: secret("PRIVATE", value=',
            "middle: 2",
            'second!: "PRIVATE" +',
            "third:",
            "tasks.nav.",
            "last: 4",
        )
    )
    logger = Mock()
    with internal_verbose_scope(logger):
        result = parse_config_tolerant(text)
    assert not logger.mock_calls
    assert get_bindings(result) == ["middle", "last"]
    assert len(result.diagnostics) == 5 and "PRIVATE" not in repr(result.diagnostics)
    assert ["masked" in d.message for d in result.diagnostics] == [False, True, True, False, False]
    assert all(d.span and d.span.snapshot is None for d in result.diagnostics)
    owners = get_config_fragments(result)
    assert [(f.name, f.masked) for f in owners] == [
        ("first", False),
        ("api.key", True),
        ("second", True),
        ("third", False),
    ]
    assert owners[-1].fragments == ()
    at = get_context(result, text.index("value=") + 6)
    assert at.assignment_target == "api.key" and at.keyword_name == "value"
    assert at.call_span and at.call_span.end.offset == text.index("\nmiddle")
    prefix = get_context(result, text.index("\nlast"))
    assert prefix.assignment_target == "tasks.nav." and prefix.member_prefix == ""
    assert prefix.replacement_span.start == prefix.replacement_span.end
    assert not get_context(result, text.index("last")).call_span


def test_directives_and_invalid_headers_have_no_call_from_a_prior_statement() -> None:
    """Limit tokens to their owner even outside valid definitions."""
    text = 'bad: invoke(\nusing "a.lclcfg"\nfoo: f(\nimport? "b.lclcfg" as app\n3bad: 2\n\nz: 4'
    result = parse_config_tolerant(text)
    assert [n.kind for n in result.document.children] == [
        "incomplete_definition",
        "using",
        "incomplete_definition",
        "import",
        "error_declaration",
        "definition",
    ]
    for offset in (
        text.index("using"),
        text.index("app"),
        text.index("3bad"),
        text.index("\n\n") + 1,
    ):
        at = get_context(result, offset)
        assert at.call_span is None and at.argument_index is None and at.assignment_target is None
    assert get_bindings(result) == ["z"]


def test_version_order_and_dotted_names_remain_visible_after_errors() -> None:
    """The first meaningful statement counts even if it was invalid."""
    text = "__LCL_VERSION__: 2\n__LCL_VERSION__: 1\nbad: (\n__LCL_VERSION__: 1\nok: 1\ntasks.nav"
    result = parse_config_tolerant(text)
    assert [d.code for d in result.diagnostics] == [
        "LCL313994",
        "LCL311991",
        "LCL121491",
        "LCL311991",
        "LCL311481",
    ]
    assert get_bindings(result) == ["ok"]
    context = get_context(result, len(text))
    assert context.assignment_target == "tasks.nav" and context.member_prefix == "nav"
    assert context.replacement_span.start.offset == text.index("nav")


def test_recovery_stops_at_a_field_prefix_after_a_continuation_error() -> None:
    """Do not consume a new declaration prefix as the tail of an earlier failure."""
    text = "bad: (\n\nignored)\ntasks.nav."
    result = parse_config_tolerant(text)
    assert [d.code for d in result.diagnostics] == ["LCL312491", "LCL311481"]
    assert get_context(result, len(text)).assignment_target == "tasks.nav."


def test_many_failures_leave_later_declarations_queryable() -> None:
    """Cap diagnostics without discarding syntax or subsequent valid declarations."""
    text = "".join(f"bad{i}: fn(\n" for i in range(2 * RECOVERY_LIMIT)) + "last: 123"
    result = parse_config_tolerant(text)
    assert len(result.diagnostics) == RECOVERY_LIMIT
    assert len(get_config_fragments(result)) == 2 * RECOVERY_LIMIT
    assert get_bindings(result) == ["last"]
    assert get_context(result, len(text)).assignment_target == "last"


@pytest.mark.parametrize("tail", ["\n", "# only\n", " # note\r\n2]"])
def test_broken_continuation_at_eof_keeps_one_gap_diagnostic(tail: str) -> None:
    """A recovery scan may reach EOF without finding another header."""
    text = "result: [1,\r\n" + tail
    result = parse_config_tolerant(text)
    (error,) = result.diagnostics
    assert error.code == "LCL312491"
    assert error.span and error.span.start.line == 2 and error.span.start.column == 1
    assert not get_config_document(result).declarations
    assert get_config_fragments(result)[0].span.end.offset == len(text)
    assert len(result.comments) == text.count("#")


def test_fstring_cursor_and_version_after_unclosed_call() -> None:
    """Separate call arguments from the version header and later incomplete f-string."""
    text = 'x: call(\n__LCL_VERSION__ : 1\nlabel: f"😀{obj.fn(day=State.\ntail: 3'
    result = parse_config_tolerant(text)
    assert [d.code for d in result.diagnostics[:2]] == ["LCL121491", "LCL311991"]
    assert get_bindings(result) == ["tail"]
    current = get_context(result, text.index("\ntail"))
    assert current.assignment_target == "label" and current.keyword_name == "day"
    assert current.receiver_span and current.receiver_span.start.offset == text.index("State")
    assert current.callee_span and current.callee_span.start.offset == text.index("obj.fn")
    assert get_context(result, text.index("tail")).call_span is None

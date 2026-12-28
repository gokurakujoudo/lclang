"""Configuration source indexing before declaration masks and file magic."""

import pytest

from lclang.config import ConfigDefinition, parse_config
from lclang.config.expression_adapter import scan_config_tokens
from lclang.lang import SourceName, SourceOrigin, SourcePosition, TokenKind, Utf16Position
from lclang.lang.ast import LclJoinedString, LclStringText
from lclang.lang.engine.lexer.fstring_parts import FStringText, FStringValue
from lclang.lang.runtime import analyze_dependencies


def test_config_tokens_preserve_headers_keywords_and_exact_physical_ranges() -> None:
    """Keep original coordinates for masked bindings, continuations and comments."""
    text = (
        "# 前言\r\n"
        "  tasks.导航.argv!: [ # ]\r\n"
        '    f"😀#{day}", duration(minutes=30),\r\n'
        "]\r\n"
        "\r\n"
        "total: x + \\ # fee\n"
        "    y\n"
        '  import? "path.lclcfg" as a.b\n'
        'using? "second.lclcfg"\n'
        'url: "using? # test!:"\n'
        'safe: using?.host ?? "local"'
    )
    document = parse_config(text)
    view = scan_config_tokens(text, origin=document.origin, revision="file-2")
    assert view.revision == "file-2"
    assert view.source.text == text
    assert [text[s.start.offset : s.end.offset] for s in view.comments] == [
        "# 前言",
        "# ]",
        "# fee",
    ]
    assert [text[s.start.offset : s.end.offset] for s in view.newlines] == ["\r\n"] * 5 + ["\n"] * 5
    assert [t.lexeme for t in view.tokens] == [
        "tasks",
        ".",
        "导航",
        ".",
        "argv",
        ":",
        "[",
        'f"😀#{day}"',
        ",",
        "duration",
        "(",
        "minutes",
        "=",
        "30",
        ")",
        ",",
        "]",
        "total",
        ":",
        "x",
        "+",
        "y",
        "import",
        '"path.lclcfg"',
        "as",
        "a",
        ".",
        "b",
        "using",
        '"second.lclcfg"',
        "url",
        ":",
        '"using? # test!:"',
        "safe",
        ":",
        "using",
        "?.",
        "host",
        "??",
        '"local"',
    ]
    assert [token.lexeme for token in view.field_tokens] == ["day"]
    for token in (*view.tokens, *view.field_tokens):
        span = token.span
        assert span.snapshot is not None and span.snapshot.text == text
        assert text[span.start.offset : span.end.offset] == token.lexeme
        assert span.start == view.source.get_position_at(span.start.offset)
        assert span.end == view.source.get_position_at(span.end.offset)


def test_config_tokens_precede_magic_replacement() -> None:
    """Retain the authored identifier even without a path for evaluation."""
    text = "path: __dir__"
    view = scan_config_tokens(text, origin=SourceOrigin(SourceName("example")))
    assert view.tokens[-1].kind == TokenKind.IDENTIFIER
    assert view.tokens[-1].lexeme == "__dir__"
    assert view.tokens[-1].span.start.offset == 6


@pytest.mark.parametrize("comment", ["# {tag}", "# {"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_continued_fstring_masks_comment_before_field_scan(comment: str, newline: str) -> None:
    """A physical comment never adds a field or breaks a valid explicit continuation."""
    text = newline.join(['x: f"""foo\\', "hello\\ " + comment, '{foo}"""'])
    document = parse_config(text)
    (definition,) = document.declarations
    assert isinstance(definition, ConfigDefinition)
    assert [ref.name for ref in analyze_dependencies(definition.expression)] == ["foo"]
    view = scan_config_tokens(text, origin=document.origin)
    assert [token.lexeme for token in view.field_tokens] == ["foo"]
    assert view.field_tokens[0].span.start.offset == text.rindex("foo")
    (span,) = view.comments
    assert span.start.offset == text.index("#")
    assert text[span.start.offset : span.end.offset] == comment
    assert span.snapshot is not None and span.snapshot.text == text
    assert view.tokens[-1].lexeme == text[3:]


@pytest.mark.parametrize("content", ["a!: 123", "using? abc", "import? xyz"])
def test_config_markers_in_continued_text_are_literal(content: str) -> None:
    """Only the start of a declaration can contain a mask or optional import marker."""
    text = "\n".join(['x!: f"""foo\\', content + "\\", '{foo}"""'])
    document = parse_config(text)
    (definition,) = document.declarations
    assert isinstance(definition, ConfigDefinition) and definition.masked
    assert isinstance(definition.expression, LclJoinedString)
    literal = definition.expression.values[0]
    assert isinstance(literal, LclStringText) and content in literal.text
    view = scan_config_tokens(text, origin=document.origin)
    token = view.tokens[-1]
    assert isinstance(token.value, FStringValue)
    assert token.value.parts[0] == FStringText(literal.text)
    assert token.lexeme == text[4:]


def test_nested_continuation_restores_inner_lexeme_and_orders_comments() -> None:
    """Merge physical and lexical comments without changing the spellings of nested fields."""
    text = "\r\n".join(
        ["x: f\"\"\"{f'''foo\\", "hello\\ # {tag}", "{name}'''}\"\"\" # tail", "y: 2 # end"]
    )
    document = parse_config(text)
    view = scan_config_tokens(text, origin=document.origin)
    nested, name = view.field_tokens
    assert nested.lexeme == "f'''foo\\\r\nhello\\ # {tag}\r\n{name}'''"
    assert name.lexeme == "name"
    assert [text[s.start.offset : s.end.offset] for s in view.comments] == [
        "# {tag}",
        "# tail",
        "# end",
    ]
    for token in (*view.tokens, *view.field_tokens):
        assert token.lexeme == text[token.span.start.offset : token.span.end.offset]


@pytest.mark.parametrize(
    "separator", ["\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
)
def test_config_comment_ends_at_each_physical_line_boundary(separator: str) -> None:
    """Configuration boundaries match splitlines even when a preceding comment includes emoji."""
    text = f"a: 1 # 😀{separator}b: 2"
    document = parse_config(text)
    _, second = document.declarations
    view = scan_config_tokens(text, origin=document.origin)
    assert [token.lexeme for token in view.tokens] == ["a", ":", "1", "b", ":", "2"]
    start = SourcePosition(2, 1, text.index("b"))
    assert view.tokens[3].span.start == second.span.start == start
    assert view.source.get_position_at(start.offset) == start
    assert view.source.convert_to_utf16(start) == Utf16Position(1, 0)
    (comment,) = view.comments
    (newline,) = view.newlines
    assert text[comment.start.offset : comment.end.offset] == "# 😀"
    assert text[newline.start.offset : newline.end.offset] == separator
    assert comment.end == newline.start and newline.end == start

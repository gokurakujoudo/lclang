"""Configuration source indexing before declaration masks and file magic."""

from lclang.config import parse_config
from lclang.config.expression_adapter import scan_config_tokens
from lclang.lang import SourceName, SourceOrigin, TokenKind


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

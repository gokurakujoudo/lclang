"""Original source slices for tools that need comments and physical newlines."""

from lclang.lang import SourceName, SourceOrigin, SourcePosition, TokenKind, scan_tokens
from lclang.lang.engine.lexer.source_tokens import scan_source_tokens


def test_source_tokens_keep_literal_and_comment_boundaries() -> None:
    """Preserve physical newlines inside a literal without splitting its token."""
    text = '服务.甲(参数="""a\r\n#😀""", # first\n flag=True)\r# 中文'
    origin = SourceOrigin(SourceName("example"))
    view = scan_source_tokens(text, origin=origin, revision="r1")
    assert view.origin == origin
    assert view.source.text == text
    assert view.revision == "r1"
    assert [text[s.start.offset : s.end.offset] for s in view.comments] == ["# first", "# 中文"]
    assert [text[s.start.offset : s.end.offset] for s in view.newlines] == ["\r\n", "\n", "\r"]
    assert view.newlines[0].end == SourcePosition(2, 1, text.index("#"))
    assert [token.lexeme for token in view.tokens] == [
        "服务",
        ".",
        "甲",
        "(",
        "参数",
        "=",
        '"""a\r\n#😀"""',
        ",",
        "flag",
        "=",
        "True",
        ")",
    ]
    spans = (*view.comments, *view.newlines, *(token.span for token in view.tokens))
    for span in spans:
        assert span.origin == origin
        assert span.snapshot is not None and span.snapshot.text == text
        assert view.source.get_position_at(span.start.offset) == span.start
        assert view.source.get_position_at(span.end.offset) == span.end
    strict = scan_tokens(text, origin=origin)
    assert strict[-1].kind == TokenKind.EOF
    assert [t.lexeme for t in strict if t.kind == TokenKind.NEWLINE] == ["\n", "\r"]
    assert (
        tuple(t for t in strict if t.kind not in (TokenKind.NEWLINE, TokenKind.EOF)) == view.tokens
    )


def test_original_nested_fstring_tokens() -> None:
    """Map repeated fields in strings and format specifications to distinct source ranges."""
    text = 'f"""#😀\r\n{ obj.call(x=1) :{width}} {f"{obj.name}"}""" # end'
    view = scan_source_tokens(text, origin=SourceOrigin(SourceName("fields")))
    assert [token.kind for token in view.tokens] == [TokenKind.FSTRING]
    assert [token.lexeme for token in view.field_tokens] == [
        "obj",
        ".",
        "call",
        "(",
        "x",
        "=",
        "1",
        ")",
        "width",
        'f"{obj.name}"',
        "obj",
        ".",
        "name",
    ]
    assert view.field_tokens[0].span.start == SourcePosition(2, 3, text.index("obj"))
    assert view.field_tokens[-3].span.start.offset == text.rindex("obj")
    for token in view.field_tokens:
        span = token.span
        assert span.snapshot is not None and span.snapshot.text == text
        assert text[span.start.offset : span.end.offset] == token.lexeme
    assert [span.start.offset for span in view.comments] == [text.index("# end")]


def test_revisions_disambiguate_identical_locations() -> None:
    """A coordinate alone does not identify an editor revision."""
    origin = SourceOrigin(SourceName("file"))
    old = scan_source_tokens("x", origin=origin, revision="1")
    new = scan_source_tokens("y", origin=origin, revision="2")
    assert old.tokens[0].span == new.tokens[0].span
    assert old.tokens[0].span.snapshot != new.tokens[0].span.snapshot
    assert old.source.text == "x" and new.source.text == "y"
    assert old != scan_source_tokens("x", origin=origin, revision="3")

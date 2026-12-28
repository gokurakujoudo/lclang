"""Configuration editor evidence, source fidelity and separation from execution."""

from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest

from lclang.config import (
    ConfigDefinition,
    ConfigDocument,
    ConfigImport,
    ConfigUsing,
    parse_config,
    parse_config_tolerant,
)
from lclang.config.expression_adapter import scan_config_tokens
from lclang.config.tolerant_parser import get_config_document, get_config_fragments
from lclang.error import LclConfigSyntaxError, LclValidationError
from lclang.lang import SourcePosition, SyntaxNode, TolerantParseResult, to_source
from lclang.lang.ast import LclJoinedString, LclName
from lclang.lang.engine.parser.tolerant_parse_result import get_source_tokens


@pytest.mark.parametrize("newline", ["\r\n", "\n", "\r"])
def test_complete_declarations_match_strict_parsing(newline: str) -> None:
    """Keep strict ordinals, masks, file magic and call coordinates for an entire draft."""
    text = newline.join(
        (
            "# 🛤️",
            "__LCL_VERSION__: 1",
            "",
            'using? f"{__dir__}/parts.lclcfg"',
            'import? f"{__dir__}/{market}.lclcfg" as region.live',
            'token!: "hidden" # literal',
            'label: f"😀{obj.fn(day=日期):{width}}"',
            'server: target?.host ?? "local"',
            "pair: 1,",
            "trailing: call(1, 2,)",
            "items: [1,",
            "    2, # two",
            "    3,]",
            "state: {'a': 9,}",
            "label: 2 + \\ # override",
            "    3",
            "",
        )
    )
    path = Path("draft.lclcfg")
    strict = parse_config(text, source_name="Editor", source_path=path)
    result = parse_config_tolerant(text, source_name="Editor", source_path=path, revision="7")
    assert type(result) is TolerantParseResult
    assert result.kind == "config" and result.revision == "7"
    assert result.origin == strict.origin and result.source.text == text
    assert type(result.document) is SyntaxNode and result.document.kind == "config"
    assert not isinstance(cast(object, result.document), ConfigDocument)
    assert get_config_document(result) == strict and not get_config_fragments(result)
    assert not result.diagnostics and not result.incomplete_nodes
    assert [child.kind for child in result.document.children] == [
        "version",
        "using",
        "import",
        *(["definition"] * 8),
    ]
    view = scan_config_tokens(text, origin=strict.origin, revision="7")
    assert result.tokens == view.tokens
    assert result.comments == view.comments and result.newlines == view.newlines
    assert get_source_tokens(result).field_tokens == view.field_tokens
    assert any(token.lexeme == "??" for token in result.tokens)
    for token in (*result.tokens, *view.field_tokens):
        assert token.lexeme == text[token.span.start.offset : token.span.end.offset]
    at = result.get_context_at(result.source.get_position_at(text.index("日期") + 1))
    assert at and at.assignment_target == "label" and at.keyword_name == "day"
    assert (
        at.callee_span and text[at.callee_span.start.offset : at.callee_span.end.offset] == "obj.fn"
    )
    assert result.get_context_at(result.comments[-1].start) is None
    with pytest.raises(LclValidationError):
        parse_config(cast(Any, result))


@pytest.mark.parametrize("text", ["", "\r\n# only\n  \r", "# note\u2028", "   "])
def test_empty_draft_keeps_layout_without_inventing_a_binding(text: str) -> None:
    """Empty input has an editor document and no active declaration."""
    result = parse_config_tolerant(text)
    assert not result.document.children and not result.diagnostics
    assert not get_config_document(result).declarations
    assert result.document.span.start == SourcePosition(1, 1, 0)
    assert result.document.span.end == result.source.get_position_at(len(text))
    assert len(result.comments) == text.count("#")
    at = result.get_context_at(result.document.span.end)
    assert at and at.assignment_target is None and at.call_span is None


def test_pathless_directives_preserve_file_magic_without_resolving_files() -> None:
    """Keep named file references available to a later static resolver."""
    text = 'using f"{__dir__}/base.lclcfg"\nimport? f"{__file__}.extra.lclcfg" as x'
    with pytest.raises(LclConfigSyntaxError):
        parse_config(text)
    with (
        patch.object(Path, "resolve", side_effect=AssertionError),
        patch.object(Path, "open", side_effect=AssertionError),
    ):
        result = parse_config_tolerant(text)
        lexical = parse_config_tolerant(text, source_path=Path("sub", "..", "main.lclcfg"))
    assert not result.diagnostics and result.origin.path is None
    assert lexical.origin.path == Path.cwd() / "main.lclcfg" and not lexical.diagnostics
    using, imported = get_config_document(result).declarations
    assert isinstance(using, ConfigUsing) and not using.optional
    assert isinstance(imported, ConfigImport) and imported.optional and imported.alias == "x"
    for item, name in ((using, "__dir__"), (imported, "__file__")):
        assert isinstance(item.target, LclJoinedString)
        assert [node.identifier for node in item.target.walk() if isinstance(node, LclName)] == [
            name
        ]
    ordinary = parse_config_tolerant("home: __dir__\nnext: 1")
    assert len(ordinary.diagnostics) == 1
    assert len(get_config_document(ordinary).declarations) == 1


def test_caller_mistakes_still_raise_validation_errors() -> None:
    """Report invalid arguments separately from mistakes in a draft."""
    wrong = cast(Any, 42)
    for name in ("source_name", "source_path", "revision"):
        with pytest.raises(LclValidationError):
            parse_config_tolerant("x: 3", **{name: wrong})
    with pytest.raises(LclValidationError):
        parse_config_tolerant(wrong)
    with pytest.raises(LclValidationError):
        parse_config_tolerant("", source_name="")
    with pytest.raises(LclValidationError):
        parse_config_tolerant("", source_path="main.py")


@pytest.mark.parametrize("gap", ["\f", "\u2028", "\x85"])
def test_original_configuration_separators_and_offsets(gap: str) -> None:
    """Match the physical boundaries used by the configuration scanner."""
    text = f'a: "😀" # note{gap}b: f"{{名称.属性}}" # next{gap}c: 2'
    result = parse_config_tolerant(text)
    assert len(result.newlines) == 2 and len(result.comments) == 2
    assert get_config_document(result) == parse_config(text)
    assert [s.start.line for s in result.newlines] == [1, 2]
    assert len(get_config_document(result).declarations) == 3
    assert result.comments[0].end == result.newlines[0].start
    context = result.get_context_at(result.source.get_position_at(text.index("属性") + 1))
    assert context and context.assignment_target == "b" and context.member_prefix == "属"
    assert context.receiver_span and context.receiver_span.start.line == 2


def test_explicit_multiline_fstring_keeps_comment_masks_and_original_lexemes() -> None:
    """A marker in a string continuation cannot corrupt the field tokens or comments."""
    text = "\n".join(['x: f"""foo\\', "hello\\ # {tag}", '{foo}"""', "tail: 2"])
    result = parse_config_tolerant(text)
    assert not result.diagnostics
    assert [t.lexeme for t in get_source_tokens(result).field_tokens] == ["foo"]
    assert result.comments[0].start.offset == text.index("#")
    assert result.tokens[2].lexeme == text[text.index('f"') : text.index("\ntail")]
    last = get_config_document(result).declarations[-1]
    assert isinstance(last, ConfigDefinition) and to_source(last.expression) == "2"

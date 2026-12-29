"""Keep physical spelling and per-occurrence meaning separate during imports."""

from pathlib import Path

from lclang.config import ConfigSources, analyze_config
from lclang.config.expression_adapter import replace_magic_nodes
from lclang.config.import_qualification import qualify_expression
from lclang.config.tolerant_parser import get_config_document
from lclang.lang import parse_expression
from lclang.lang.ast import LclList
from lclang.lang.engine.parser.tolerant_parse_result import get_source_tokens
from lclang.lang.runtime.dependency.ast_dependency_analysis import analyze_dependencies

ROOT = (
    'import "defs.lclcfg" as left\nimport "defs.lclcfg" as right\ndisplay: left.total + right.total'
)
DEFS = 'rate: 1\nhidden!: 9\ntotal: rate + 1\ncaption: f"{rate}"'


def test_editor_tokens_can_be_shared_but_an_import_keeps_its_own_symbols() -> None:
    """Completion and navigation use the active alias even at identical source offsets."""
    sources = ConfigSources()
    sources.define_source("defs.lclcfg", DEFS, revision="original")
    result = analyze_config(ROOT, source_path="main.lclcfg", sources=sources)
    assert not result.diagnostics
    root, left, right = (doc.syntax for doc in result.documents)
    assert left is not right and left.source is right.source
    assert get_source_tokens(left).tokens is get_source_tokens(right).tokens
    assert get_source_tokens(left).field_tokens is get_source_tokens(right).field_tokens
    assert (
        get_config_document(left).declarations[0] is not get_config_document(right).declarations[0]
    )
    for owner, alias in enumerate(("left", "right"), 1):
        position = root.source.get_position_at(ROOT.index(alias + ".total") + len(alias) + 1)
        labels = {c.label for c in result.get_completions_at(position)}
        assert labels == {"rate", "total", "caption"}
        target = left.source.get_position_at(DEFS.index("rate +"))
        symbol = result.find_definition_at(target, document_id=owner)
        assert symbol and symbol.qualified_name == f"{alias}.rate" and symbol.document_id == owner

    edited = ConfigSources()
    edited.define_source("defs.lclcfg", "total: unknown", revision="edited")
    changed = analyze_config(ROOT, source_path="main.lclcfg", sources=edited)
    assert changed.documents[1].syntax.source is not left.source
    assert [(d.document_id, d.span.start.offset) for d in changed.diagnostics if d.span] == [
        (1, 7),
        (2, 7),
    ]
    assert not result.diagnostics and left.source.text == DEFS


def test_qualification_changes_only_free_names_and_shares_unchanged_subtrees() -> None:
    """The lambda parameter shadows a free name in two neighboring elements."""
    node = parse_expression('[left, (left -> left)(0), f"{left}"]')
    assert isinstance(node, LclList)
    assert qualify_expression(node, set(), "pkg") is node
    free = {(str(ref.name), ref.span) for ref in analyze_dependencies(node)}
    result = qualify_expression(node, free, "pkg")
    assert isinstance(result, LclList) and result.span is node.span
    assert result.elements[1] is node.elements[1]
    assert [str(ref.name) for ref in analyze_dependencies(result)] == ["pkg.left", "pkg.left"]
    assert [ref.span for ref in analyze_dependencies(result)] == [
        ref.span for ref in analyze_dependencies(node)
    ]


def test_file_magic_inside_formatted_fields_leaves_other_names_intact() -> None:
    """Preserve the physical spans and the untouched format specification."""
    node = parse_expression('[0, f"{__dir__}", f"{left:{width}}"]')
    assert isinstance(node, LclList)
    path = Path("config") / "task.lclcfg"
    result = replace_magic_nodes(node, path)
    assert isinstance(result, LclList)
    assert result.elements[0] is node.elements[0]
    assert result.elements[1].span is node.elements[1].span
    assert result.elements[2] is node.elements[2]
    assert [str(ref.name) for ref in analyze_dependencies(result)] == ["left", "width"]
    assert replace_magic_nodes(result, path) is result

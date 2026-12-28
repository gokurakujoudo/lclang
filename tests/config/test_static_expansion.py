"""Exercise source order, alias qualification and original positions through the public API."""

from pathlib import Path

import pytest

from lclang.config import ConfigSchema, ConfigSources, analyze_config, parse_config_tolerant
from lclang.error import ConfigurationErrorCode as Code
from lclang.error import LclValidationError
from lclang.lang.analysis import AnalysisResult, Symbol
from lclang.lang.types import TypeEnvironment


def find_winner(result: AnalysisResult, path: str) -> Symbol:
    """Select the last declaration that has a given full path."""
    return next(item for item in reversed(result.symbols) if item.qualified_name == path)


def test_aliased_overrides_and_forward_references() -> None:
    """Apply an outer override to one occurrence and keep another import independent."""
    sources = ConfigSources()
    sources.define_source("part.lclcfg", "y: x + seed\nx: 2", revision="child")
    text = (
        'seed: 10\nimport f"{__dir__}/part.lclcfg" as left\n'
        'import "part.lclcfg" as right\nleft.x: 7.5\nout: left.y'
    )
    draft = parse_config_tolerant(text, source_path="main.lclcfg")
    result = analyze_config(draft, sources=sources)
    assert result.diagnostics == ()
    assert result.documents[0].syntax is draft
    assert find_winner(result, "out").type.name == "float"
    assert find_winner(result, "right.y").type.name == "int"
    assert [s.document_id for s in result.symbols if s.qualified_name == "left.x"] == [1, 0]
    for doc_id, prefix, expected in ((1, "left", "float"), (2, "right", "int")):
        doc = result.documents[doc_id]
        assert doc.syntax.revision == "child" and doc.alias == prefix
        assert doc.introduction_span and doc.introduction_span.start.line == doc_id + 1
        query = result.get_type_at(doc.syntax.source.get_position_at(3), document_id=doc_id)
        assert query and query.name == expected
        (reference,) = [r for r in result.references if r.document_id == doc_id and r.name == "x"]
        assert reference.symbol_id == find_winner(result, f"{prefix}.x").symbol_id


def test_nested_imports_and_includes_share_the_correct_roots() -> None:
    """A nested import sees the enclosing local roots while keeping its own locals."""
    sources = ConfigSources()
    sources.define_source(
        "nested/base.lclcfg",
        'using f"{__dir__}/part.lclcfg"\nimport "inner.lclcfg" as service\nresult: service.total',
    )
    sources.define_source("nested/part.lclcfg", "rate: 2")
    sources.define_source("nested/inner.lclcfg", "total: rate + amount\namount: 3")
    text = 'rate: "outer"\nimport "nested/base.lclcfg" as parts.nav\nanswer: parts.nav.result'
    result = analyze_config(text, sources=sources, source_path="tasks.lclcfg")
    assert not result.diagnostics
    assert find_winner(result, "answer").type.name == "int"
    assert [doc.parent_id for doc in result.documents] == [None, 0, 1, 1]
    assert [edge.document_id for edge in result.imports] == [1, 2, 3]
    assert result.imports[-1].site.chain == (
        (str(Path("tasks.lclcfg").absolute()), "", text.index("import")),
    )


def test_repeated_alias_does_not_capture_an_external_name() -> None:
    """A later introduction under the same alias cannot qualify an earlier external name."""
    sources = ConfigSources()
    sources.define_source("a.lclcfg", "value: seed")
    sources.define_source("b.lclcfg", "seed: 2")
    host = TypeEnvironment()
    host.define_variable("seed", str)
    text = 'import "a.lclcfg" as m\nimport "b.lclcfg" as m'
    result = analyze_config(
        text, sources=sources, source_path="main.lclcfg", environment=host.freeze()
    )
    assert not result.diagnostics
    assert find_winner(result, "m.value").type.name == "str"
    assert find_winner(result, "m.seed").type.name == "int"


def test_schema_uses_effective_names_and_keeps_sticky_masks() -> None:
    """The final binding owns the range and an earlier mask protects the diagnostic."""
    schema = ConfigSchema()
    schema.define_field("tasks.*.priority", int)
    schema.define_field("tasks.*.argv", list[str])
    sources = ConfigSources()
    sources.define_source("task.lclcfg", 'priority: "secret"\r\nargv: ["python", 9]')
    text = 'tasks.nav.priority!: 42\nimport "task.lclcfg" as tasks.nav\ntasks.nav.argv: ["run"]'
    result = analyze_config(text, source_path="tasks.lclcfg", sources=sources, schema=schema)
    (issue,) = result.diagnostics
    assert issue.document_id == 1 and issue.span and issue.span.start.line == 1
    assert issue.code == Code.E41_FIELD_TYPE_MISMATCH
    assert not issue.actual_type and "secret" not in repr(issue)


def test_child_recovery_and_diagnostics_keep_their_document_ids() -> None:
    """Preserve physical offsets and still check valid declarations after a broken one."""
    sources = ConfigSources()
    sources.define_source("draft.lclcfg", "broken: [1,\nnext: 3\nlast: missing")
    text = 'using "draft.lclcfg"\nanswer: next'
    result = analyze_config(text, source_path="main.lclcfg", sources=sources)
    assert find_winner(result, "answer").type.name == "int"
    syntax, name = result.diagnostics
    assert syntax.document_id == name.document_id == 1
    assert syntax.related_locations[0].document_id == 1
    assert name.code == "LCL151311" and name.span and name.span.start.line == 3
    query = result.get_type_at(result.documents[1].syntax.source.get_position_at(9), document_id=1)
    assert query and query.name == "int"


def test_optional_missing_and_existing_empty_namespaces() -> None:
    """An empty file reserves a real namespace. A skipped source contributes no symbol."""
    sources = ConfigSources()
    sources.mark_missing("absent.lclcfg")
    sources.define_source("blank.lclcfg", "")
    text = 'import? "absent.lclcfg" as absent\nimport "blank.lclcfg" as blank'
    result = analyze_config(text, source_path="main.lclcfg", sources=sources)
    assert not result.diagnostics
    assert not any(s.qualified_name == "absent" for s in result.symbols)
    assert find_winner(result, "blank").kind == "proxy"
    conflict = analyze_config(text + "\nblank: 2", source_path="main.lclcfg", sources=sources)
    (issue,) = conflict.diagnostics
    assert issue.span and issue.related_locations


def test_catalog_cannot_disagree_with_root_revision() -> None:
    """Reusing a root text is valid only when its revision and contents match."""
    sources = ConfigSources()
    sources.define_source("root.lclcfg", "a: 1", revision="v1")
    result = analyze_config("a: 1", source_path="root.lclcfg", sources=sources, revision="v1")
    assert not result.diagnostics
    with pytest.raises(LclValidationError) as failure:
        analyze_config("a: 1", source_path="root.lclcfg", sources=sources, revision="v2")
    assert failure.value.code == Code.E42_DUPLICATE_DOCUMENT

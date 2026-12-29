"""Check that directive analysis uses only detached editor text and path metadata."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from lclang.config import ConfigLoadLimits, parse_config_tolerant
from lclang.config.analysis.config_sources import ConfigSources, snapshot_sources
from lclang.config.analysis.import_graph import ImportGraph
from lclang.error import ConfigurationErrorCode as Code
from lclang.error import LclValidationError


def test_detached_catalog_and_conflicting_registration() -> None:
    """An absent key, a confirmed absence and empty text are different states."""
    sources = ConfigSources()
    assert not snapshot_sources(None).documents
    first = snapshot_sources(sources).documents
    sources.define_source("blank.lclcfg", "", source_name="Draft", revision="v1")
    sources.define_source(Path("temp/../blank.lclcfg"), "", source_name="Draft", revision="v1")
    sources.mark_missing("missing.lclcfg")
    sources.mark_missing(Path("missing.lclcfg"))
    assert not first
    snapshot = snapshot_sources(sources).documents
    blank = snapshot[Path("blank.lclcfg").absolute()]
    assert blank and blank.text == "" and blank.revision == "v1"
    assert snapshot[Path("missing.lclcfg").absolute()] is None
    with pytest.raises(LclValidationError) as failure:
        sources.define_source("blank.lclcfg", "secret-value")
    assert failure.value.code == Code.E42_DUPLICATE_DOCUMENT
    assert "secret-value" not in str(failure.value)
    with pytest.raises(LclValidationError) as failure:
        sources.mark_missing("blank.lclcfg")
    assert failure.value.code == Code.E42_DUPLICATE_DOCUMENT
    with pytest.raises(LclValidationError):
        sources.define_source("missing.lclcfg", "")
    invalid: Any = 21
    with pytest.raises(LclValidationError):
        snapshot_sources(invalid)
    with pytest.raises(LclValidationError):
        sources.mark_missing(invalid)
    with pytest.raises(LclValidationError):
        sources.define_source("bad.txt", "")
    with pytest.raises(LclValidationError):
        sources.define_source("name.lclcfg", invalid)
    with pytest.raises(LclValidationError):
        sources.define_source("name.lclcfg", "", source_name=" ")


def test_repeat_expansion_and_cycle_locations() -> None:
    """Every occurrence gets its own document, including repeated imports and empty files."""
    sources = ConfigSources()
    sources.define_source(
        "parts/base.lclcfg", 'using "../root.lclcfg"\nvalue: 5', source_name="Part", revision="5"
    )
    sources.mark_missing("optional.lclcfg")
    sources.define_source("empty.lclcfg", "")
    text = (
        'using f"{__dir__}/parts/base.lclcfg"\r\n'
        ' import "__dir__/parts/base.lclcfg" as second\n'
        'using? "optional.lclcfg"\n'
        'import "empty.lclcfg" as empty\n'
        'using f"{market}.lclcfg"'
    )
    with (
        patch.object(Path, "open", side_effect=AssertionError),
        patch.object(Path, "resolve", side_effect=AssertionError),
    ):
        syntax = parse_config_tolerant(text, source_path="root.lclcfg", revision="A")
        graph = ImportGraph(
            syntax,
            snapshot_sources(sources),
            ConfigLoadLimits(
                max_sources=4,
                max_characters=len(text) + len('using "../root.lclcfg"\nvalue: 5'),
                max_declarations=7,
            ),
        )
    assert [(d.parent_id, d.alias) for d in graph.documents] == [
        (None, None),
        (0, None),
        (0, "second"),
        (0, "empty"),
    ]
    assert graph.documents[1].syntax is not graph.documents[2].syntax
    assert graph.documents[1].syntax.origin.name == "Part"
    assert [i.status for i in graph.edges.values()] == [
        "resolved",
        "cycle",
        "resolved",
        "cycle",
        "missing",
        "resolved",
        "unresolved",
    ]
    assert [(d.code, d.document_id) for d in graph.diagnostics] == [
        (Code.E23_CYCLE, 1),
        (Code.E23_CYCLE, 2),
        (Code.E42_UNRESOLVED_TARGET, 0),
    ]
    site = graph.edges[2, 0].site
    assert site.revision == "5"
    assert site.chain == ((str(Path("root.lclcfg").absolute()), "A", text.index("import")),)


@pytest.mark.parametrize(
    ("target", "owner", "code"),
    [
        ('"base.lclcfg"', None, Code.E42_SOURCE_CONTEXT_REQUIRED),
        ('f"{__dir__}/base.lclcfg"', None, Code.E42_SOURCE_CONTEXT_REQUIRED),
        ('f"{__file__}"', "root.lclcfg", Code.E23_CYCLE),
        ('f"{__dir__!r}/base.lclcfg"', "root.lclcfg", Code.E42_UNRESOLVED_TARGET),
        ('f"{market()}.lclcfg"', "root.lclcfg", Code.E42_UNRESOLVED_TARGET),
        ('f""', "root.lclcfg", Code.E24_USING_TARGET_MUST_EVALUATE_TO_NON_EMPTY_TEXT),
        ('f"{__dir__}/file.txt"', "root.lclcfg", Code.E24_USING_TARGET_MUST_END_IN_LCLCFG),
        ('"unknown.lclcfg"', "root.lclcfg", Code.E42_UNRESOLVED_TARGET),
        ('"missing.lclcfg"', "root.lclcfg", Code.E21_FILE_MISSING),
    ],
)
def test_unavailable_targets(target: str, owner: str | None, code: Code) -> None:
    """Report the reason an introduction could not produce a document."""
    sources = ConfigSources()
    sources.mark_missing("missing.lclcfg")
    root = parse_config_tolerant(f"using {target}", source_path=owner)
    graph = ImportGraph(root, snapshot_sources(sources), ConfigLoadLimits())
    (problem,) = graph.diagnostics
    assert problem.code == code
    assert problem.span and problem.span.start.offset == 0
    assert graph.edges[0, 0].document_id is None and len(graph.documents) == 1


@pytest.mark.parametrize(
    ("limits", "code"),
    [
        (ConfigLoadLimits(max_depth=1), Code.E23_CONFIG_USING_DEPTH_LIMIT_EXCEEDED),
        (ConfigLoadLimits(max_sources=1), Code.E23_CONFIG_SOURCE_LIMIT_EXCEEDED),
        (ConfigLoadLimits(max_characters=24), Code.E23_CONFIG_CHARACTER_LIMIT_EXCEEDED),
        (ConfigLoadLimits(max_declarations=1), Code.E23_CONFIG_DECLARATION_LIMIT_EXCEEDED),
    ],
)
def test_optional_sources_still_consume_limits(limits: ConfigLoadLimits, code: Code) -> None:
    """A confirmed source must fit the remaining budget even under using?."""
    sources = ConfigSources()
    sources.define_source("child.lclcfg", "child.value: 1")
    root = parse_config_tolerant('using? "child.lclcfg"', source_path="root.lclcfg")
    graph = ImportGraph(root, snapshot_sources(sources), limits)
    (problem,) = graph.diagnostics
    assert problem.code == code
    assert graph.edges[0, 0].status == "invalid"

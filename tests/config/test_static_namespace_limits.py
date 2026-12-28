"""Check source limits and namespace validation against the loader's expansion rules."""

import pytest

from lclang.config import ConfigLoadLimits, ConfigSources, analyze_config
from lclang.error import ConfigurationErrorCode, DataModelErrorCode
from lclang.lang.types import TypeEnvironment


@pytest.mark.parametrize("host", [True, False])
def test_nested_empty_namespace_reserves_its_ancestors(host: bool) -> None:
    """A parent must remain a namespace even without concrete children."""
    sources = ConfigSources()
    sources.define_source("empty.lclcfg", "")
    env = TypeEnvironment()
    text = 'import "empty.lclcfg" as m.sub'
    if host:
        env.define_variable("m", int)
    else:
        text += "\nm: 1"
    result = analyze_config(
        text, source_path="main.lclcfg", sources=sources, environment=env.freeze()
    )
    (issue,) = result.diagnostics
    assert issue.code == DataModelErrorCode.E42_NAMESPACE_BINDING_CONFLICT
    assert issue.span and issue.document_id == 0


@pytest.mark.parametrize("override", [True, False])
def test_parent_cannot_repair_invalid_import(override: bool) -> None:
    """Validate every named child before applying the importer's final overrides."""
    sources = ConfigSources()
    sources.define_source("part.lclcfg", "a: 1\na.b: 2")
    text = 'import "part.lclcfg" as m'
    if override:
        text += "\nm.a: FRAME_PROXY"
    result = analyze_config(text, source_path="main.lclcfg", sources=sources)
    (issue,) = result.diagnostics
    assert issue.code == DataModelErrorCode.E41_SCOPED_BINDING_PREFIX_CONFLICT
    assert issue.document_id == 1 and issue.related_locations[0].document_id == 1


def test_confirmed_absence_is_not_an_expansion() -> None:
    """Check the request budget first, release absent targets and count actual depth."""
    sources = ConfigSources()
    sources.mark_missing("gone.lclcfg")
    sources.define_source("yes.lclcfg", "x: 1")
    text = 'using? "gone.lclcfg"'
    denied = analyze_config(
        text, source_path="main.lclcfg", sources=sources, limits=ConfigLoadLimits(max_sources=1)
    )
    assert denied.diagnostics[0].code == ConfigurationErrorCode.E23_CONFIG_SOURCE_LIMIT_EXCEEDED
    shallow = analyze_config(
        text, source_path="main.lclcfg", sources=sources, limits=ConfigLoadLimits(max_depth=1)
    )
    assert not shallow.diagnostics
    result = analyze_config(
        text + '\nusing "yes.lclcfg"',
        source_path="main.lclcfg",
        sources=sources,
        limits=ConfigLoadLimits(max_sources=2),
    )
    assert not result.diagnostics and result.imports[1].status == "resolved"

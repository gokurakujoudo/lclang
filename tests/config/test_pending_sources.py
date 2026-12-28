"""Limit uncertain introductions to the places where they can provide a binding."""

import pytest

from lclang.config import ConfigSources, analyze_config
from lclang.error import ConfigurationErrorCode, DataModelErrorCode, LanguageErrorCode


@pytest.mark.parametrize("target", ['"pending.lclcfg"', 'f"{market}.lclcfg"'])
def test_unresolved_using_only_defers_names_inside_its_scope(target: str) -> None:
    """Defer local uses in the alias and its includes, but keep sibling errors."""
    sources = ConfigSources()
    sources.define_source(
        "part.lclcfg",
        f'using {target}\nresult: missing\nusing "more.lclcfg"\nimport "nested.lclcfg" as child',
    )
    sources.define_source("more.lclcfg", "more: missing")
    sources.define_source("nested.lclcfg", "nested: missing")
    sources.define_source("other.lclcfg", "other: missing")
    text = 'import "part.lclcfg" as m\nimport "other.lclcfg" as n\nz: missing\nx: m.missing'
    result = analyze_config(text, sources=sources, source_path="root.lclcfg")
    assert [(issue.document_id, issue.code) for issue in result.diagnostics] == [
        (0, LanguageErrorCode.E51_UNKNOWN_SYMBOL),
        (1, ConfigurationErrorCode.E42_UNRESOLVED_TARGET),
        (4, LanguageErrorCode.E51_UNKNOWN_SYMBOL),
    ]


def test_unconfirmed_optional_alias_is_only_a_possible_namespace() -> None:
    """Distinguish possible, absent and confirmed namespaces even for empty files."""
    text = 'import? "pending.lclcfg" as m\nm: 1'
    sources = ConfigSources()
    pending = analyze_config(text, sources=sources, source_path="root.lclcfg")
    assert [d.code for d in pending.diagnostics] == [ConfigurationErrorCode.E42_UNRESOLVED_TARGET]
    sources.mark_missing("pending.lclcfg")
    absent = analyze_config(text, sources=sources, source_path="root.lclcfg")
    assert not absent.diagnostics
    sources = ConfigSources()
    sources.define_source("pending.lclcfg", "")
    existing = analyze_config(text, sources=sources, source_path="root.lclcfg")
    assert [d.code for d in existing.diagnostics] == [
        DataModelErrorCode.E42_NAMESPACE_BINDING_CONFLICT
    ]

"""Limit uncertain introductions to the places where they can provide a binding."""

from datetime import date

import pytest

from lclang.config import ConfigSchema, ConfigSources, analyze_config
from lclang.error import ConfigurationErrorCode, DataModelErrorCode, LanguageErrorCode
from lclang.lang.types import TypeEnvironment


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


@pytest.mark.parametrize("nested", [False, True])
def test_pending_using_can_override_or_shadow_a_known_binding(nested: bool) -> None:
    """Keep the old binding provisional until the host selects a file or confirms absence."""
    sources = ConfigSources()
    sources.define_source("uk.lclcfg", "priority: 1")
    schema = ConfigSchema()
    schema.define_field("tasks.*.priority", int)
    target = 'using? f"{market}.lclcfg"'
    if nested:
        sources.define_source("part.lclcfg", f"{target}\nvalue: priority")
        lookup = 'import "part.lclcfg" as rules\ntasks.nav.priority: rules.value'
    else:
        lookup = f"{target}\ntasks.nav.priority: priority"
    text = f'priority: "bad"\n{lookup}\ntasks.fx.priority: "wrong"'
    pending = analyze_config(text, sources=sources, schema=schema, source_path="root.lclcfg")
    assert [issue.code for issue in pending.diagnostics].count(
        ConfigurationErrorCode.E41_FIELD_TYPE_MISMATCH
    ) == 1
    assert (
        next(s.type for s in pending.symbols if s.qualified_name == "tasks.nav.priority").kind
        == "unknown"
    )
    site = pending.imports[-1].site
    sources.map_target(site, "uk.lclcfg")
    selected = analyze_config(text, sources=sources, schema=schema, source_path="root.lclcfg")
    assert [d.code for d in selected.diagnostics] == [
        ConfigurationErrorCode.E41_FIELD_TYPE_MISMATCH
    ]
    assert (
        next(s.type for s in selected.symbols if s.qualified_name == "tasks.nav.priority").name
        == "int"
    )
    sources.map_target(site, None)
    absent = analyze_config(text, sources=sources, schema=schema, source_path="root.lclcfg")
    assert [d.code for d in absent.diagnostics] == [
        ConfigurationErrorCode.E41_FIELD_TYPE_MISMATCH
    ] * 2


def test_later_bindings_and_locals_win_even_when_a_file_is_pending() -> None:
    """Follow the actual insertion order of nested files and preserve local variables."""
    sources = ConfigSources()
    sources.define_source("before.lclcfg", 'old: "before"\nvalues.old: "before"')
    sources.define_source("middle.lclcfg", 'using? f"{market}.lclcfg"\nnew: "after"')
    sources.define_source("after.lclcfg", 'values.new: "after"')
    text = (
        'using "before.lclcfg"\nusing "middle.lclcfg"\nusing "after.lclcfg"\n'
        "a: old\nb: values.old\nc: new\nd: values.new\n"
        "local: [old for old in [1]]"
    )
    result = analyze_config(text, sources=sources, source_path="root.lclcfg")
    assert [issue.code for issue in result.diagnostics] == [
        ConfigurationErrorCode.E42_UNRESOLVED_TARGET
    ]
    types = {s.qualified_name: s.type for s in result.symbols if s.kind == "definition"}
    assert types["a"].kind == types["b"].kind == "unknown"
    assert types["c"].name == types["d"].name == "str"
    assert types["local"].args[0].name == "int"


@pytest.mark.parametrize("callee", ["previous", "alias"])
def test_pending_overrides_do_not_constrain_forwarded_arguments(callee: str) -> None:
    """Defer both direct and aliased calls until an earlier function is confirmed."""
    host = TypeEnvironment()
    host.define_variable("day", date)
    sources = ConfigSources()
    sources.define_source("identity.lclcfg", "previous: c -> c")
    text = (
        'previous: c -> c.prev_bd(day)\nusing? f"{market}.lclcfg"\n'
        f"alias: previous\nouter: x -> {callee}(x)\ny: outer(1)"
    )
    environment = host.freeze()
    draft = analyze_config(text, environment=environment, sources=sources)
    assert [item.code for item in draft.diagnostics] == [
        ConfigurationErrorCode.E42_UNRESOLVED_TARGET
    ]
    refs = [r for r in draft.references if r.name == "previous"]
    assert refs and all(r.symbol_id is None for r in refs)
    assert next(s.type for s in draft.symbols if s.name == "y").kind == "unknown"
    site = draft.imports[0].site
    sources.map_target(site, "identity.lclcfg")
    selected = analyze_config(text, environment=environment, sources=sources)
    assert not selected.diagnostics
    assert next(s.type for s in selected.symbols if s.name == "y").name == "int"
    replacement = next(s for s in selected.symbols if s.document_id == 1 and s.name == "previous")
    assert all(
        r.symbol_id == replacement.symbol_id for r in selected.references if r.name == "previous"
    )
    sources.map_target(site, None)
    absent = analyze_config(text, environment=environment, sources=sources)
    (issue,) = absent.diagnostics
    assert issue.code == LanguageErrorCode.E52_ARGUMENT_TYPE_MISMATCH
    assert issue.span and issue.span.start.line == 5

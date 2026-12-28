"""Check host mappings for dynamic paths through the public configuration analyzer."""

from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from lclang.config import (
    ConfigLoadLimits,
    ConfigSchema,
    ConfigSources,
    ImportSite,
    analyze_config,
    parse_config_tolerant,
)
from lclang.error import ConfigurationErrorCode as Code
from lclang.error import DataModelErrorCode, LanguageErrorCode, LclValidationError
from lclang.lang.types import TypeEnvironment


def test_unresolved_market_preserves_local_diagnostics_and_snapshot_identity() -> None:
    """Map business data without running the function or opening a file."""

    def market() -> str:
        raise AssertionError("The host supplies this selection.")

    declarations = TypeEnvironment()
    declarations.define_function("market", market)
    environment = declarations.freeze()
    schema = ConfigSchema()
    schema.define_field("tasks.*.priority", int)
    sources = ConfigSources()
    sources.define_source("rules/UK.lclcfg", "priority: 17", revision="uk")
    text = (
        'import? f"{__dir__}/rules/{market()}.lclcfg" as rules\n'
        "tasks.nav.priority: rules.priority\n"
        'tasks.fx.priority: "bad"\n'
        "unrelated: missing\n"
    )
    draft = parse_config_tolerant(text, source_name="editor", revision="r2")
    with (
        patch.object(Path, "open", side_effect=AssertionError),
        patch.object(Path, "resolve", side_effect=AssertionError),
    ):
        first = analyze_config(draft, sources=sources, schema=schema, environment=environment)
        (unknown,) = first.imports
        assert unknown.site == ImportSite("editor", "r2", 0)
        assert [d.code for d in first.diagnostics] == [
            Code.E42_UNRESOLVED_TARGET,
            Code.E41_FIELD_TYPE_MISMATCH,
            LanguageErrorCode.E51_UNKNOWN_SYMBOL,
        ]
        sources.map_target(unknown.site, "rules/../rules/UK.lclcfg")
        second = analyze_config(draft, sources=sources, schema=schema, environment=environment)
    assert unknown.status == "unresolved" and unknown.target_path is None
    (selected,) = second.imports
    assert selected.status == "resolved" and selected.document_id == 1
    assert selected.target_path == str(Path("rules/UK.lclcfg").absolute())
    assert [d.code for d in second.diagnostics] == [
        Code.E41_FIELD_TYPE_MISMATCH,
        LanguageErrorCode.E51_UNKNOWN_SYMBOL,
    ]
    location = draft.source.get_position_at(text.index("rules.priority") + len("rules."))
    before, after = first.get_type_at(location), second.get_type_at(location)
    assert before and before.kind == "unknown"
    assert after and after.name == "int"


def test_missing_empty_and_unavailable_targets_do_not_share_a_status() -> None:
    """Skip only a directly missing optional file, preserving existing empty namespaces."""
    sources = ConfigSources()
    sources.mark_missing("missing.lclcfg")
    sources.define_source("empty.lclcfg", "")
    sources.define_source("parent.lclcfg", 'using "missing.lclcfg"')
    text = (
        'using? f"{market}.lclcfg"\n'
        'using f"{market}.lclcfg"\n'
        'import? f"{market}.lclcfg" as unknown\n'
        'import? f"{market}.lclcfg" as existing\n'
        'import? f"{market}.lclcfg" as absent\n'
        'import? f"{market}.lclcfg" as parent\n'
    )
    draft = parse_config_tolerant(text, source_path="root.lclcfg")
    initial = analyze_config(draft)
    targets = (None, None, "unknown.lclcfg", "empty.lclcfg", "missing.lclcfg", "parent.lclcfg")
    for occurrence, path in zip(initial.imports, targets, strict=True):
        sources.map_target(occurrence.site, path)
    final = analyze_config(draft, sources=sources)
    assert [item.status for item in final.imports] == [
        "missing",
        "missing",
        "unresolved",
        "resolved",
        "missing",
        "resolved",
        "missing",
    ]
    assert [(d.code, d.document_id) for d in final.diagnostics] == [
        (Code.E21_FILE_MISSING, 0),
        (Code.E42_UNRESOLVED_TARGET, 0),
        (Code.E21_FILE_MISSING, 2),
    ]
    namespaces = {item.name for item in final.symbols if item.document_id == 0}
    assert "existing" in namespaces and "absent" not in namespaces


def test_dynamic_selections_follow_ancestor_revisions_and_alias_placements() -> None:
    """Each copy of a shared template can choose a different child."""
    sources = ConfigSources()
    sources.define_source("template.lclcfg", 'using f"{market}.lclcfg"', revision="r1")
    sources.define_source("UK.lclcfg", "priority: 1")
    sources.define_source("JP.lclcfg", 'priority: "local"')
    text = 'import "template.lclcfg" as first\nimport "template.lclcfg" as second'
    draft = parse_config_tolerant(text, source_path="root.lclcfg", revision="7")
    parent, first, _, second = analyze_config(draft, sources=sources).imports
    assert first.site.offset == second.site.offset and first.site.chain != second.site.chain
    sources.map_target(parent.site, None)
    sources.map_target(first.site, "UK.lclcfg")
    sources.map_target(second.site, Path("JP.lclcfg"))
    result = analyze_config(draft, sources=sources)
    assert not result.diagnostics
    values = {
        item.qualified_name: item.type.name for item in result.symbols if item.name == "priority"
    }
    assert values == {"first.priority": "int", "second.priority": "str"}
    edited = parse_config_tolerant(text, source_path="root.lclcfg", revision="8")
    stale = analyze_config(edited, sources=sources)
    assert [(d.code, d.document_id) for d in stale.diagnostics] == [
        (Code.E42_STALE_IMPORT_MAPPING, 1),
        (Code.E42_STALE_IMPORT_MAPPING, 2),
    ]
    assert all(d.severity == "information" for d in stale.diagnostics)
    assert [item.status for item in stale.imports] == ["resolved", "unresolved"] * 2
    sources.map_target(stale.imports[1].site, "UK.lclcfg")
    sources.map_target(stale.imports[3].site, "UK.lclcfg")
    assert not analyze_config(edited, sources=sources).diagnostics


def test_map_target_validates_before_replacing_a_selection() -> None:
    """Preserve earlier selections when a catalog update fails."""
    sources = ConfigSources()
    text = 'using? f"{market}.lclcfg"'
    (initial,) = analyze_config(text).imports
    sources.map_target(initial.site, "first.lclcfg")
    sources.map_target(initial.site, None)
    with pytest.raises(LclValidationError) as failure:
        sources.map_target(cast(ImportSite, "site"), "replacement.lclcfg")
    assert failure.value.code == Code.E42_STALE_IMPORT_MAPPING
    with pytest.raises(LclValidationError) as failure:
        sources.map_target(initial.site, "bad.txt")
    assert failure.value.code == Code.E11_CONFIG_SOURCE_PATH_MUST_END_IN_LCLCFG
    final = analyze_config(text, sources=sources)
    assert final.imports[0].status == "missing" and not final.diagnostics


def test_unknown_alias_deferred_until_confirmed() -> None:
    """Reserve the alias only after the selected text exists in the catalog."""
    text = 'import? f"{__dir__}/rules/{market}.lclcfg" as m\nm: 1'
    sources = ConfigSources()
    first = analyze_config(text, source_path="root.lclcfg", revision="1", sources=sources)
    assert [d.code for d in first.diagnostics] == [Code.E42_UNRESOLVED_TARGET]
    site = first.imports[0].site
    sources.map_target(site, None)
    second = analyze_config(text, source_path="root.lclcfg", revision="1", sources=sources)
    assert not second.diagnostics
    third = analyze_config(text, source_path="root.lclcfg", revision="2", sources=sources)
    assert [d.code for d in third.diagnostics] == [Code.E42_STALE_IMPORT_MAPPING]
    sources.map_target(third.imports[0].site, "UK.lclcfg")
    pending = analyze_config(text, source_path="root.lclcfg", revision="2", sources=sources)
    assert [d.code for d in pending.diagnostics] == [Code.E42_UNRESOLVED_TARGET]
    sources.define_source("UK.lclcfg", "")
    resolved = analyze_config(text, source_path="root.lclcfg", revision="2", sources=sources)
    assert [d.code for d in resolved.diagnostics] == [
        DataModelErrorCode.E42_NAMESPACE_BINDING_CONFLICT
    ]


def test_pending_expansion_does_not_ignore_unknown_sibling() -> None:
    """Let a repeated import resolve one template without deferring its sibling."""
    text = 'import "part.lclcfg" as first\nimport "part.lclcfg" as second\nx: missing'
    sources = ConfigSources()
    sources.define_source("part.lclcfg", 'using? f"{market}.lclcfg"\na: missing', revision="A")
    one = analyze_config(text, source_path="root.lclcfg", revision="1", sources=sources)
    sources.map_target(one.imports[3].site, None)
    two = analyze_config(text, source_path="root.lclcfg", revision="1", sources=sources)
    assert [(d.document_id, d.code) for d in two.diagnostics] == [
        (0, LanguageErrorCode.E51_UNKNOWN_SYMBOL),
        (1, Code.E42_UNRESOLVED_TARGET),
        (2, LanguageErrorCode.E51_UNKNOWN_SYMBOL),
    ]
    sources.map_target(one.imports[1].site, "UK.lclcfg")
    sources.define_source("UK.lclcfg", "missing: 1")
    three = analyze_config(text, source_path="root.lclcfg", revision="1", sources=sources)
    assert [(d.document_id, d.code) for d in three.diagnostics] == [
        (0, LanguageErrorCode.E51_UNKNOWN_SYMBOL),
        (3, LanguageErrorCode.E51_UNKNOWN_SYMBOL),
    ]


def test_mapped_targets_follow_the_same_cycle_and_depth_checks() -> None:
    """A dynamic introduction must obey the source graph's regular limits."""
    sources = ConfigSources()
    text = 'using? f"{market}.lclcfg"'
    root = parse_config_tolerant(text, source_path="root.lclcfg")
    (edge,) = analyze_config(root).imports
    sources.map_target(edge.site, "root.lclcfg")
    cycle = analyze_config(root, sources=sources)
    assert cycle.imports[0].status == "cycle"
    assert [d.code for d in cycle.diagnostics] == [Code.E23_CYCLE]
    sources.map_target(edge.site, "child.lclcfg")
    sources.define_source("child.lclcfg", "")
    limited = analyze_config(root, sources=sources, limits=ConfigLoadLimits(max_depth=1))
    assert limited.imports[0].status == "invalid"
    assert [d.code for d in limited.diagnostics] == [Code.E23_CONFIG_USING_DEPTH_LIMIT_EXCEEDED]

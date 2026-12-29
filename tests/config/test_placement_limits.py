"""Document placements count actual expansions, including cached children."""

import asyncio
from pathlib import Path

import pytest

from lclang.config import (
    ConfigLoader,
    ConfigLoadLimits,
    ConfigSources,
    ResolvedConfigSource,
    analyze_config,
)
from lclang.error import ConfigurationErrorCode as Code
from lclang.error import LclConfigCycleError, LclConfigLimitError, LclValidationError
from tests.config.support import MappingResolver

ROOT = Path("root.lclcfg")
CHILD = Path("child.lclcfg")
ALIASES = 'import "child.lclcfg" as first\nimport? "child.lclcfg" as second\n'


@pytest.mark.parametrize("limit", [False, True, 0, -1, 2.5, "3"])
def test_optional_budget_still_checks_explicit_values(limit: object) -> None:
    """Only None disables the ceiling."""
    with pytest.raises(LclValidationError) as caught:
        ConfigLoadLimits(max_placements=limit)  # type: ignore[arg-type]
    assert caught.value.code == Code.E25_CONFIG_LOAD_LIMITS_MUST_BE_POSITIVE_INTEGERS


@pytest.mark.asyncio
async def test_cached_imports_count_again_only_within_each_load() -> None:
    """Concurrent requests share parsed files but have independent placement budgets."""
    resolver = MappingResolver({ROOT: ALIASES, CHILD: "value: 42"})
    limits = ConfigLoadLimits(max_sources=2, max_declarations=3, max_placements=3)
    loader = ConfigLoader(resolver, limits)
    left, right = await asyncio.gather(loader.load(ROOT), loader.load(ROOT))
    again = await loader.load(ROOT)
    for config in (left, right, again):
        assert set(config.definitions) == {"first.value", "second.value"}
    assert resolver.calls == dict.fromkeys(resolver.texts, 1)
    assert loader.declarations == 3


@pytest.mark.asyncio
async def test_limit_blocks_second_alias_and_preserves_route_on_retry() -> None:
    """An existing optional file consumes a placement and retains its line number."""
    resolver = MappingResolver({ROOT: ALIASES, CHILD: "value: 42"})
    loader = ConfigLoader(resolver, ConfigLoadLimits(max_placements=2))
    for _ in range(2):
        with pytest.raises(LclConfigLimitError) as caught:
            await loader.load(ROOT)
        assert caught.value.code == "LCL323532"
        intro = caught.value.config_stack[-1]
        assert intro.declaration_span is not None
        assert intro.declaration_span.start.line == 2
        assert intro.target == "child.lclcfg"
    assert resolver.calls == dict.fromkeys(resolver.texts, 1)


@pytest.mark.asyncio
async def test_repeated_using_stops_before_the_next_subtree() -> None:
    """Three distinct files can generate thousands of placement requests."""
    text = 'using "child.lclcfg"\n' * 100 + 'using "later.lclcfg"'
    resolver = MappingResolver({ROOT: text, CHILD: 'using "leaf.lclcfg"', Path("leaf.lclcfg"): ""})
    loader = ConfigLoader(resolver, ConfigLoadLimits(max_placements=6))
    with pytest.raises(LclConfigLimitError) as caught:
        await loader.load(ROOT)
    assert caught.value.code == "LCL323532"
    assert [entry.target for entry in caught.value.config_stack] == [
        None,
        "child.lclcfg",
        "leaf.lclcfg",
    ]
    span = caught.value.config_stack[1].declaration_span
    assert span is not None and span.start.line == 3
    assert len(resolver.calls) == 3 and sum(resolver.calls.values()) == 3


@pytest.mark.asyncio
async def test_optional_absence_uses_no_placement_and_cycles_keep_their_code() -> None:
    """The child must exist and satisfy the ancestry rules before being counted."""

    class Resolver(MappingResolver):
        async def resolve(
            self, path: Path, *, importer: ResolvedConfigSource | None
        ) -> ResolvedConfigSource:
            if path.name == "absent.lclcfg":
                raise FileNotFoundError(path)
            return await super().resolve(path, importer=importer)

    text = 'using? "absent.lclcfg"\nusing "child.lclcfg"'
    loader = ConfigLoader(
        Resolver({ROOT: text, CHILD: "value: 3"}), ConfigLoadLimits(max_placements=2)
    )
    assert set((await loader.load(ROOT)).definitions) == {"value"}
    cyclic = MappingResolver({ROOT: 'using "root.lclcfg"'})
    with pytest.raises(LclConfigCycleError):
        await ConfigLoader(cyclic, ConfigLoadLimits(max_placements=1)).load(ROOT)


def test_static_graph_counts_each_resolved_alias_and_skips_missing_files() -> None:
    """The rejected directive has no document or descendants."""
    sources = ConfigSources()
    sources.define_source(CHILD, "value: 42")
    sources.mark_missing("absent.lclcfg")
    text = 'using? "absent.lclcfg"\n' + ALIASES
    result = analyze_config(
        text, source_path=ROOT, sources=sources, limits=ConfigLoadLimits(max_placements=2)
    )
    assert [edge.status for edge in result.imports] == ["missing", "resolved", "invalid"]
    assert [edge.document_id for edge in result.imports] == [None, 1, None]
    (diagnostic,) = result.diagnostics
    assert diagnostic.code == "LCL323532" and diagnostic.document_id == 0
    assert diagnostic.span is not None and diagnostic.span.start.line == 3
    assert len(result.documents) == 2
    complete = analyze_config(text, source_path=ROOT, sources=sources)
    assert [edge.status for edge in complete.imports] == ["missing", "resolved", "resolved"]
    assert not complete.diagnostics


@pytest.mark.asyncio
async def test_unlimited_default_keeps_large_repeated_expansions() -> None:
    """The new optional ceiling leaves callers with old positional arguments unaffected."""
    loader = ConfigLoader(
        MappingResolver({ROOT: 'using "child.lclcfg"\n' * 100, CHILD: ""}),
        ConfigLoadLimits(2, 2, 5000, 100),
    )
    assert loader.limits.max_placements is None
    assert not (await loader.load(ROOT)).definitions
    assert len(loader.identities) == 2

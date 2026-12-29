"""Follow complete target expressions at the point where each file is introduced."""

from unittest.mock import patch

import pytest

from lclang.config import ConfigSources, analyze_config, parse_config_tolerant
from lclang.error import ConfigurationErrorCode as Code
from lclang.lang import Utf16Position
from lclang.lang.types import TypeEnvironment


@pytest.mark.parametrize("keyword", ["using", "using?", "import", "import?"])
def test_target_keeps_earlier_definition_across_mappings_and_edits(keyword: str) -> None:
    """A later override affects ordinary values, including ones above the directive."""
    alias = " as rules" if keyword.startswith("import") else ""
    text = (
        'market: "US"\r\n'
        "before: market\r\n"
        f'{keyword} f"{{__dir__}}/🌎/{{market}}.lclcfg"{alias}\r\n'
        'market: "UK"\r\n'
        "report: market"
    )
    draft = parse_config_tolerant(text, source_path="root.lclcfg", revision="1")
    source = draft.source
    position = source.get_position_at
    path = position(text.index("{market}") + 1)
    assert source.convert_to_utf16(path) == Utf16Position(
        2, len(keyword) + len(' f"{__dir__}/🌎/{') + 1
    )
    sources = ConfigSources()
    sources.define_source("US.lclcfg", 'market: "child"')
    first = analyze_config(draft, sources=sources)
    sources.map_target(first.imports[0].site, "US.lclcfg")
    mapped = analyze_config(draft, sources=sources)
    stale = analyze_config(text, source_path="root.lclcfg", revision="2", sources=sources)
    assert [d.code for d in first.diagnostics] == [Code.E42_UNRESOLVED_TARGET]
    assert [d.code for d in stale.diagnostics] == [Code.E42_STALE_IMPORT_MAPPING]
    assert mapped.imports[0].status == "resolved" and not mapped.diagnostics
    for result in (first, mapped, stale):
        target = result.find_definition_at(path)
        assert target and target.span and target.span.start == position(0)
        assert target is result.find_definition_at(position(0))
        (use,) = result.find_references_of(position(0))
        assert use.span.start == path and use.span.end.offset == path.offset + len("market")
        later = result.find_definition_at(position(text.rindex("market")))
        assert later and later.span and later.span.start.line == 4
        assert [ref.span.start.line for ref in result.find_references_of(later.span.start)] == [
            2,
            5,
        ]


def test_target_does_not_see_itself_later_values_or_load_time_overrides() -> None:
    """Missing selection inputs stay unbound, even after the file is known."""
    text = 'import? f"{rules}/{market}/{external}.lclcfg" as rules\nmarket: "UK"'
    sources = ConfigSources()
    sources.define_source("part.lclcfg", "external: 1")
    sources.map_target(analyze_config(text).imports[0].site, "part.lclcfg")
    result = analyze_config(text, sources=sources)
    assert not result.diagnostics
    assert [(r.name, r.symbol_id) for r in result.references] == [
        ("rules", None),
        ("market", None),
        ("external", None),
    ]
    position = result.documents[0].syntax.source.get_position_at
    for name in ("market", "rules"):
        assert result.find_definition_at(position(text.index(name))) is None
        assert result.find_references_of(position(text.rindex(name))) == ()


def test_pending_include_affects_only_later_targets_until_an_explicit_replacement() -> None:
    """An unresolved include can replace earlier declarations, including earlier includes."""
    text = (
        'market: "US"\nusing? f"{market}.lclcfg"\n'
        'import? f"{market}.lclcfg" as one\n'
        'market: "UK"\nusing? f"{market}.lclcfg"'
    )
    sources = ConfigSources()
    sources.define_source("other.lclcfg", 'market: "JP"')
    pending = analyze_config(text, sources=sources)
    pos = pending.documents[0].syntax.source.get_position_at
    second = pos(text.index("{market}", text.index("import")) + 1)
    assert pending.find_definition_at(second) is None
    assert [ref.span.start.line for ref in pending.find_references_of(pos(0))] == [2]
    latest = pending.find_definition_at(pos(text.rindex("market")))
    assert latest and latest.span and latest.span.start.line == 4
    first = pending.imports[0].site
    sources.map_target(first, None)
    absent = analyze_config(text, sources=sources)
    assert [ref.span.start.line for ref in absent.find_references_of(pos(0))] == [2, 3]
    sources.map_target(first, "other.lclcfg")
    selected = analyze_config(text, sources=sources)
    replacement = selected.find_definition_at(second)
    assert replacement and replacement.document_id == 1 and replacement.span
    (use,) = selected.find_references_of(replacement.span.start, document_id=1)
    assert use.document_id == 0 and use.span.start == second


def test_nested_imports_share_includes_and_keep_each_import_independent() -> None:
    """Two expansions of a template use separate definitions at equal offsets."""
    sources = ConfigSources()
    template = (
        'import? f"{market}.lclcfg" as unavailable\n'
        'market: "local"\nusing "include.lclcfg"\n'
        'import? f"{market}.lclcfg" as selected'
    )
    included = 'import? f"{market}.lclcfg" as before\nmarket: "included"'
    sources.define_source("template.lclcfg", template)
    sources.define_source("include.lclcfg", included)
    text = (
        'market: "parent"\nimport "template.lclcfg" as rates.us\n'
        'import? f"{rates.us.market}.lclcfg" as first\n'
        'import "template.lclcfg" as rates.us\n'
        "import? f\"{rates.us['market']}.lclcfg\" as second"
    )
    result = analyze_config(text, source_path="root.lclcfg", sources=sources)
    root = result.documents[0].syntax.source.get_position_at
    assert result.find_references_of(root(0)) == ()
    for owner, line, offset in ((1, 3, text.index("us.market") + 3), (3, 5, text.rindex("market"))):
        local = result.documents[owner].syntax.source.get_position_at
        child = result.documents[owner + 1].syntax.source.get_position_at
        assert result.find_definition_at(local(template.index("market")), document_id=owner) is None
        before = result.find_definition_at(child(included.index("market")), document_id=owner + 1)
        assert (
            before and before.document_id == owner and before.span and before.span.start.line == 2
        )
        after = result.find_definition_at(local(template.rindex("market")), document_id=owner)
        assert after and after.document_id == owner + 1 and after.span
        assert after.qualified_name == "rates.us.market"
        assert result.find_definition_at(root(offset)) is after
        refs = result.find_references_of(after.span.start, document_id=owner + 1)
        assert [(ref.document_id, ref.span.start.line) for ref in refs] == [(0, line), (owner, 4)]


def test_path_members_share_host_symbols_without_calling_the_host_or_opening_files() -> None:
    """A host method can be inspected even when the target also needs a runtime input."""

    class Market:
        def select(self, code: str) -> str:
            raise AssertionError("No selection runs during analysis.")

    host = TypeEnvironment()
    host.define_namespace("markets", Market)
    text = 'import? f"{markets.select(code)}.lclcfg" as rules\nlookup: markets.select'
    with patch("pathlib.Path.read_text", side_effect=AssertionError):
        result = analyze_config(text, environment=host.freeze())
    assert [d.code for d in result.diagnostics] == [Code.E42_UNRESOLVED_TARGET]
    pos = result.documents[0].syntax.source.get_position_at
    method = result.find_definition_at(pos(text.index("select")))
    assert method and method.name == "select" and method.document_id is None
    assert result.find_definition_at(pos(text.rindex("select"))) is method
    assert [
        ref.span.start.line for ref in result.find_references_of(pos(text.index("select")))
    ] == [1, 2]


def test_qualified_host_input_shares_implicit_prefix_and_leaf_with_ordinary_uses() -> None:
    """A qualified host variable creates its own namespace before the first file."""
    host = TypeEnvironment()
    host.define_variable("cfg.market", str)
    text = 'import f"{cfg.market}.lclcfg" as x\nreport: cfg.market'
    result = analyze_config(text, environment=host.freeze())
    assert [d.code for d in result.diagnostics] == [Code.E42_UNRESOLVED_TARGET]
    pos = result.documents[0].syntax.source.get_position_at
    leaf = result.find_definition_at(pos(text.index("market")))
    assert leaf and leaf.qualified_name == "cfg.market" and leaf.document_id is None
    assert leaf is result.find_definition_at(pos(text.rindex("market")))
    for name in ("cfg", "market"):
        refs = result.find_references_of(pos(text.index(name)))
        assert [ref.span.start.offset for ref in refs] == [text.index(name), text.rindex(name)]
        assert refs[0].symbol_id is not None and refs[0].symbol_id == refs[1].symbol_id
    assert result.find_definition_at(pos(text.index("cfg"))) is None


def test_target_enum_alias_shares_the_declared_member_with_ordinary_uses() -> None:
    """Resolve a qualified enum through a preceding alias without evaluating it."""
    text = (
        'alias: calendars.DayType\nimport f"{alias.BusinessDay}.lclcfg" as a\n'
        "report: alias.BusinessDay"
    )
    result = analyze_config(text)
    pos = result.documents[0].syntax.source.get_position_at
    member = result.find_definition_at(pos(text.index("BusinessDay")))
    assert member and member.qualified_name == "calendars.DayType.BusinessDay"
    assert member is result.find_definition_at(pos(text.rindex("BusinessDay")))
    uses = result.find_references_of(pos(text.index("BusinessDay")))
    assert [ref.span.start.line for ref in uses] == [2, 3]


def test_alias_chain_uses_only_the_definitions_available_at_each_directive() -> None:
    """A forward declaration, a later replacement and a cycle affect different calls."""
    text = (
        'kind: chosen\nimport? f"{kind.BusinessDay}.lclcfg" as before\n'
        'chosen: calendars.DayType\nimport? f"{kind.BusinessDay}.lclcfg" as ready\n'
        'chosen: kind\nimport? f"{kind.BusinessDay}.lclcfg" as loop\n'
        'chosen: "string"\nimport? f"{kind.BusinessDay}.lclcfg" as after'
    )
    result = analyze_config(text)
    members = [ref for ref in result.references if ref.name == "BusinessDay"]
    assert [ref.span.start.line for ref in members] == [2, 4, 6, 8]
    assert [ref.symbol_id is not None for ref in members] == [False, True, False, False]
    member = result.find_definition_at(members[1].span.start)
    assert member and member.qualified_name == "calendars.DayType.BusinessDay"


def test_target_runtime_marker_selects_host_without_reusing_an_old_value() -> None:
    """A required replacement still hides the host, unlike a runtime input."""
    host = TypeEnvironment()
    host.define_variable("market", str)
    host.define_variable("place", str)
    text = (
        'market: "old"\nmarket: RUNTIME_OVERRIDE\nplace: NEED_OVERRIDE\n'
        'import f"{market}/{place}.lclcfg" as x\nreport: market'
    )
    result = analyze_config(text, environment=host.freeze())
    pos = result.documents[0].syntax.source.get_position_at
    target = result.find_definition_at(pos(text.index("{market}") + 1))
    assert target and target.kind == "variable" and target.document_id is None
    assert target is result.find_definition_at(pos(text.rindex("market")))
    assert result.find_references_of(pos(0)) == ()
    required = result.find_definition_at(pos(text.rindex("place")))
    assert required and required.span and required.span.start.line == 3


def test_imported_enum_alias_keeps_its_local_root_and_rejects_pending_overrides() -> None:
    """The parent can use the alias until an unresolved import may replace its source."""
    sources = ConfigSources()
    sources.define_source("day.lclcfg", "kind: choices.day\nchoices.day: calendars.DayType")
    text = (
        'choices.day: "parent"\nimport "day.lclcfg" as rules\n'
        'import? f"{rules.kind.BusinessDay}.lclcfg" as selected\n'
        'import? "update.lclcfg" as rules.choices\n'
        'import? f"{rules.kind.BusinessDay}.lclcfg" as later'
    )
    result = analyze_config(text, sources=sources, source_path="root.lclcfg")
    pos = result.documents[0].syntax.source.get_position_at
    member = result.find_definition_at(pos(text.index("BusinessDay")))
    assert member and member.qualified_name == "calendars.DayType.BusinessDay"
    assert result.find_definition_at(pos(text.rindex("BusinessDay"))) is None
    sources.mark_missing("update.lclcfg")
    known = analyze_config(text, sources=sources, source_path="root.lclcfg")
    refs = known.find_references_of(pos(text.index("BusinessDay")))
    assert [ref.span.start.line for ref in refs] == [3, 5]


def test_nested_alias_sees_external_name_until_its_parent_shadows_it() -> None:
    """An imported alias can still use the host before the enclosing file overrides it."""
    sources = ConfigSources()
    sources.define_source("child.lclcfg", "kind: calendars.DayType")
    sources.define_source(
        "template.lclcfg",
        'import "child.lclcfg" as rules\n'
        'import? f"{rules.kind.BusinessDay}.lclcfg" as before\n'
        'calendars: "local"\n'
        'import? f"{rules.kind.BusinessDay}.lclcfg" as after',
    )
    result = analyze_config(
        'import "template.lclcfg" as rates', source_path="root.lclcfg", sources=sources
    )
    first, last = (ref for ref in result.references if ref.name == "BusinessDay")
    assert first.document_id == 1 and first.span.start.line == 2
    chosen = result.find_definition_at(first.span.start, document_id=1)
    assert chosen and chosen.qualified_name == "calendars.DayType.BusinessDay"
    assert last.span.start.line == 4 and last.symbol_id is None


def test_host_prefix_does_not_take_a_later_import_alias_or_override() -> None:
    """Keep earlier uses distinct from explicit namespace and field declarations."""
    host = TypeEnvironment()
    host.define_variable("cfg.region.market", str)
    text = (
        "import? f\"{cfg.region['market']}.lclcfg\" as x\n"
        'import "data.lclcfg" as cfg.region\nreport: cfg.region.market'
    )
    sources = ConfigSources()
    sources.define_source("data.lclcfg", 'market: "UK"')
    result = analyze_config(
        text, source_path="root.lclcfg", sources=sources, environment=host.freeze()
    )
    pos = result.documents[0].syntax.source.get_position_at
    target = result.find_definition_at(pos(text.index("market")))
    assert target and target.qualified_name == "cfg.region.market" and target.document_id is None
    assert result.find_definition_at(pos(text.index("region"))) is None
    alias = result.find_definition_at(pos(text.rindex("region")))
    assert alias and alias.span and alias.span.start.line == 2
    field = result.find_definition_at(pos(text.rindex("market")))
    assert field and field.document_id == 1
    for name in ("region", "market"):
        (ref,) = result.find_references_of(pos(text.index(name)))
        assert ref.span.start.line == 1


def test_later_alias_does_not_replace_implicit_prefix_in_an_earlier_target() -> None:
    """A prefix can acquire a declaration without changing an earlier use."""
    text = (
        'zone.market: "US"\nimport? f"{zone.market}.lclcfg" as selected\n'
        'import "empty.lclcfg" as zone\nusing? f"{zone.market}.lclcfg"'
    )
    sources = ConfigSources()
    sources.define_source("empty.lclcfg", "")
    result = analyze_config(text, sources=sources, source_path="root.lclcfg")
    pos = result.documents[0].syntax.source.get_position_at
    assert result.find_definition_at(pos(text.index("{zone") + 1)) is None
    alias = result.find_definition_at(pos(text.rindex("zone")))
    assert alias and alias.span and alias.span.start.line == 3
    assert [ref.span.start.line for ref in result.find_references_of(alias.span.start)] == [4]
    assert [ref.span.start.line for ref in result.find_references_of(pos(0))] == [2, 4]


def test_pending_child_include_masks_its_inputs_and_exports_but_keeps_locals() -> None:
    """An unresolved child cannot replace a root name or a parameter."""
    child = (
        'market: "US"\nusing? "overrides.lclcfg"\n'
        'import? f"{len(market)}-{(v -> v)(1)}.lclcfg" as selection'
    )
    text = 'import "child.lclcfg" as rates\n' 'import? f"{len(rates.market)}.lclcfg" as next'
    sources = ConfigSources()
    sources.define_source("child.lclcfg", child)
    result = analyze_config(text, sources=sources, source_path="root.lclcfg")
    root = result.documents[0].syntax.source.get_position_at
    at = result.documents[1].syntax.source.get_position_at
    assert result.find_definition_at(at(child.index("len")), document_id=1) is None
    assert result.find_definition_at(at(child.rindex("market")), document_id=1) is None
    local = result.find_definition_at(at(child.index("-> v") + 3), document_id=1)
    assert local and local.kind == "parameter" and local.span
    assert local.span.start == at(child.index("v ->"))
    builtin = result.find_definition_at(root(text.index("len")))
    assert builtin and builtin.name == "len" and builtin.document_id is None
    alias = result.find_definition_at(root(text.rindex("rates")))
    assert alias and alias.span and alias.span.start.line == 1
    assert result.find_definition_at(root(text.index("market"))) is None
    sources.mark_missing("overrides.lclcfg")
    confirmed = analyze_config(text, sources=sources, source_path="root.lclcfg")
    target = confirmed.find_definition_at(root(text.index("market")))
    assert target and target.document_id == 1 and target.span and target.span.start == at(0)
    assert [
        ref.document_id for ref in confirmed.find_references_of(target.span.start, document_id=1)
    ] == [0, 1]

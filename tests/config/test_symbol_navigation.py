"""Resolve configuration uses through the effective symbol rather than the text."""

from lclang.config import parse_config
from lclang.config.analysis.declaration_index import index_config
from lclang.config.expression_adapter import scan_config_tokens
from lclang.lang.analysis.symbol_navigation import build_navigation


def test_override_history_and_qualified_uses_preserve_individual_identities() -> None:
    """Keep shadowed bindings while navigating forward uses and proxy subscripts."""
    text = (
        'summary: f"🛤️{tasks.nav.day}"\r\n'
        'tasks.nav.day!: "private"\r\n'
        'other: tasks.nav["day"]\r\n'
        "tasks.nav.day: next_day\r\n"
        "next_day: 1\r\n"
    )
    doc = parse_config(text)
    index = index_config(doc, source=scan_config_tokens(text, origin=doc.origin))
    navigation = build_navigation(index.scope.symbols, index.scope.references)
    effective = index.effective["tasks.nav.day"].symbol
    assert navigation.find_definition_at(text.index("day")) is effective
    assert navigation.find_definition_at(text.index('"day"') + 2) is effective
    assert navigation.find_definition_at(text.index("day!")) is index.declarations[1].symbol
    assert not navigation.find_references_of(text.index("day!"))
    assert not navigation.find_definition_at(text.index("!"))
    assert not navigation.find_definition_at(text.index("private"))
    uses = navigation.find_references_of(text.index("day:"))
    assert [r.span.start.offset for r in uses] == [text.index("day"), text.index('"day"')]
    assert all(r.span.snapshot is None for r in uses)
    assert effective.span and effective.span.snapshot is None
    assert navigation.find_definition_at(text.index("tasks")) is None
    assert len(navigation.find_references_of(text.index("tasks"))) == 2


def test_recursive_function_name_and_local_with_the_same_name_do_not_merge() -> None:
    """Resolve recursive calls without capturing a same-named local argument."""
    text = "previous: (day) -> previous(day)\nother: (previous) -> previous\nresult: previous(1)"
    doc = parse_config(text)
    index = index_config(doc, source=scan_config_tokens(text, origin=doc.origin))
    navigation = build_navigation(index.scope.symbols, index.scope.references)
    previous = index.effective["previous"].symbol
    assert navigation.find_definition_at(text.rindex("previous")) is previous
    assert len(navigation.find_references_of(0)) == 2
    local = navigation.find_definition_at(text.index("previous\n"))
    assert local and local.kind == "parameter" and local.symbol_id != previous.symbol_id
    assert len(navigation.find_references_of(text.index("previous\n"))) == 1

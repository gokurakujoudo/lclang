"""Resolve configuration uses through the effective symbol rather than the text."""

from lclang.config import analyze_config


def test_override_history_and_qualified_uses_preserve_individual_identities() -> None:
    """Keep shadowed bindings while navigating forward uses and proxy subscripts."""
    text = (
        'summary: f"🛤️{tasks.nav.day}"\r\n'
        'tasks.nav.day!: "private"\r\n'
        'other: tasks.nav["day"]\r\n'
        "tasks.nav.day: next_day\r\n"
        "next_day: 1\r\n"
    )
    navigation = analyze_config(text)
    position = navigation.documents[0].syntax.source.get_position_at
    original, effective = (
        symbol for symbol in navigation.symbols if symbol.qualified_name == "tasks.nav.day"
    )
    assert original.symbol_id != effective.symbol_id
    assert navigation.find_definition_at(position(text.index("day"))) is effective
    assert navigation.find_definition_at(position(text.index('"day"') + 2)) is effective
    assert navigation.find_definition_at(position(text.index("day!"))) is original
    assert not navigation.find_references_of(position(text.index("day!")))
    assert not navigation.find_definition_at(position(text.index("!")))
    assert not navigation.find_definition_at(position(text.index("private")))
    uses = navigation.find_references_of(position(text.index("day:")))
    assert [r.span.start.offset for r in uses] == [text.index("day"), text.index('"day"')]
    assert all(r.span.snapshot is None for r in uses)
    assert effective.span and effective.span.snapshot is None
    assert navigation.find_definition_at(position(text.index("tasks"))) is None
    assert len(navigation.find_references_of(position(text.index("tasks")))) == 2


def test_recursive_function_name_and_local_with_the_same_name_do_not_merge() -> None:
    """Resolve recursive calls without capturing a same-named local argument."""
    text = "previous: (day) -> previous(day)\nother: (previous) -> previous\nresult: previous(1)"
    navigation = analyze_config(text)
    position = navigation.documents[0].syntax.source.get_position_at
    previous = navigation.find_definition_at(position(0))
    assert previous and previous.kind == "function"
    assert navigation.find_definition_at(position(text.rindex("previous"))) is previous
    assert len(navigation.find_references_of(position(0))) == 2
    local = navigation.find_definition_at(position(text.index("previous\n")))
    assert local and local.kind == "parameter" and local.symbol_id != previous.symbol_id
    assert len(navigation.find_references_of(position(text.index("previous\n")))) == 1

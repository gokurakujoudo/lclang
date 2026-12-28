"""Reuse uncertain bindings in editor queries and navigation across revisions."""

from enum import StrEnum

from lclang.config import ConfigSources, analyze_config
from lclang.lang.types import TypeEnvironment


def test_pending_enum_preserves_unrelated_completions_and_recovers_members() -> None:
    """Do not build an anonymous enum class for an unresolved host name."""

    class TaskState(StrEnum):
        READY = "ready"

    host = TypeEnvironment()
    host.define_enum("TaskState", TaskState)
    environment = host.freeze()
    sources = ConfigSources()
    sources.define_source("empty.lclcfg", "")
    text = 'using? f"{market}.lclcfg"\npriority: 1\nx: pri\ny: TaskState.'
    draft = analyze_config(text, sources=sources, environment=environment)
    position = draft.documents[0].syntax.source.get_position_at
    prefix = position(text.index("pri\n") + 3)
    assert "priority" in {choice.label for choice in draft.get_completions_at(prefix)}
    cursor = position(len(text))
    assert draft.get_completions_at(cursor) == ()
    for target in (None, "empty.lclcfg"):
        sources.map_target(draft.imports[0].site, target)
        resolved = analyze_config(text, sources=sources, environment=environment)
        assert [c.label for c in resolved.get_completions_at(cursor)] == ["READY"]


def test_unconfirmed_definition_has_no_navigation_target_or_old_type() -> None:
    """Distinguish a potential replacement from an explicit absence and a selected file."""
    sources = ConfigSources()
    sources.define_source("uk.lclcfg", "priority: 1")
    text = 'priority: "bad"\nusing? f"{market}.lclcfg"\nanswer: priority'
    result = analyze_config(text, sources=sources)
    position = result.documents[0].syntax.source.get_position_at
    use = position(text.rindex("priority"))
    assert not result.find_definition_at(use)
    assert result.find_references_of(position(0)) == ()
    context = result.get_context_at(use)
    assert context
    visible = {s.name: s for s in context.visible_symbols}
    assert visible["priority"].type.kind == "unknown"
    choices = [c for c in result.get_completions_at(position(len(text))) if c.label == "priority"]
    assert len(choices) == 1 and choices[0].type and choices[0].type.kind == "unknown"
    sources.map_target(result.imports[0].site, "uk.lclcfg")
    selected = analyze_config(text, sources=sources)
    target = selected.find_definition_at(use)
    assert target and target.document_id == 1 and target.type.name == "int"
    assert target.span
    (reference,) = selected.find_references_of(target.span.start, document_id=1)
    assert reference.span.start == use and reference.document_id == 0
    sources.map_target(result.imports[0].site, None)
    absent = analyze_config(text, sources=sources)
    original = absent.find_definition_at(use)
    assert original and original.document_id == 0 and original.type.name == "str"
    assert selected.find_definition_at(use) is target
    assert result.find_definition_at(use) is None


def test_pending_local_include_only_weakens_completions_in_that_scope() -> None:
    """A sibling document can still offer the original type of the shared name."""
    sources = ConfigSources()
    sources.define_source("pending.lclcfg", 'using? f"{market}.lclcfg"\nanswer: priority')
    sources.define_source("sibling.lclcfg", "answer: priority")
    text = 'priority: 3\nimport "pending.lclcfg" as one\nimport "sibling.lclcfg" as two'
    result = analyze_config(text, source_path="root.lclcfg", sources=sources)
    for doc_id, expected in ((1, "unknown"), (2, "named")):
        source = result.documents[doc_id].syntax.source
        use = source.get_position_at(source.text.index("priority"))
        context = result.get_context_at(use, document_id=doc_id)
        assert context
        symbols = {s.name: s for s in context.visible_symbols}
        assert symbols["priority"].type.kind == expected
        assert bool(result.find_definition_at(use, document_id=doc_id)) == (doc_id == 2)


def test_pending_include_invalidates_old_path_members_but_not_later_ones() -> None:
    """Keep both labels available and reserve a concrete type for the final declaration."""
    text = 'rates.old: "past"\nusing? f"{market}.lclcfg"\nrates.new: 2\nanswer: rates.'
    result = analyze_config(text)
    cursor = result.documents[0].syntax.source.get_position_at(len(text))
    items = {c.label: c.type for c in result.get_completions_at(cursor)}
    old = items["old"]
    new = items["new"]
    assert old and old.kind == "unknown"
    assert new and new.name == "int"

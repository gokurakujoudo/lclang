"""Match per-occurrence navigation to physical documents and host declarations."""

from lclang.config import ConfigSources, analyze_config
from lclang.lang.types import TypeEnvironment


def test_repeated_imports_link_includes_and_alias_local_overrides() -> None:
    """Follow a shared root name and a separately overridden imported name."""
    sources = ConfigSources()
    sources.define_source("defs.lclcfg", 'using "child.lclcfg"\nrate: 2', revision="1")
    sources.define_source("child.lclcfg", "total: rate + seed", revision="2")
    text = (
        'seed: 1\nimport "defs.lclcfg" as left\nimport "defs.lclcfg" as right\n'
        "left.rate: 4\nx: left.total\ny: right.total"
    )
    result = analyze_config(text, source_path="main.lclcfg", sources=sources)
    assert not result.diagnostics
    position = result.documents[0].syntax.source.get_position_at
    refs = result.find_references_of(position(0))
    assert [(r.document_id, r.span.start.offset) for r in refs] == [(2, 14), (4, 14)]
    for alias, owner, rate_owner in (("left", 2, 0), ("right", 4, 3)):
        cursor = position(text.index(f"{alias}.total"))
        namespace = result.find_definition_at(cursor)
        assert namespace and namespace.span
        assert namespace.span.start == position(text.index(alias))
        offset = cursor.offset + len(alias) + 1
        destination = result.find_definition_at(position(offset))
        assert destination and destination.document_id == owner
        assert destination.span and destination.span.start.offset == 0
        assert destination.qualified_name == f"{alias}.total"
        (back,) = result.find_references_of(destination.span.start, document_id=owner)
        assert back.document_id == 0 and back.span.start.offset == offset
        source = result.documents[owner].syntax.source
        rate = result.find_definition_at(source.get_position_at(7), document_id=owner)
        assert rate and rate.document_id == rate_owner and rate.span
        assert rate.span.start.line == (4 if rate_owner == 0 else 2)
    assert not result.find_references_of(
        result.documents[1].syntax.source.get_position_at(21), document_id=1
    )


def test_member_identity_and_original_business_argument_spans() -> None:
    """Locate a host method and multiline business argument without invoking it."""

    class Dependencies:
        def task(self, name: str) -> bool:
            raise AssertionError("Analysis must never look up a task.")

    types = TypeEnvironment()
    types.define_namespace("dep", Dependencies)
    source = (
        'title: "🛤️"\r\na: dep.task(\r\n  "publish_prices",\r\n)\r\n'
        'b: dep.task("publish_prices")'
    )
    result = analyze_config(source, environment=types.freeze())
    assert not result.diagnostics
    position = result.documents[0].syntax.source.get_position_at
    first = position(source.index("task"))
    method = result.find_definition_at(first)
    assert method and method.name == "task" and method.document_id is None
    assert result.find_definition_at(position(source.rindex("task"))) is method
    assert [r.span.start.line for r in result.find_references_of(first)] == [2, 5]
    context = result.documents[0].syntax.get_context_at(position(source.index("prices")))
    assert context and context.callee_span
    callee = context.callee_span
    assert source[callee.start.offset : callee.end.offset] == "dep.task"
    (argument,) = context.argument_spans
    assert argument.start.line == 3
    assert source[argument.start.offset : argument.end.offset] == '"publish_prices"'


def test_dotted_declaration_and_reference_use_their_own_physical_ranges() -> None:
    """Treat the full declared name as one target and uses as separate segments."""
    text = "tasks.nav.priority: 1\nx: tasks.nav.priority"
    result = analyze_config(text)
    position = result.documents[0].syntax.source.get_position_at
    symbol = result.find_definition_at(position(0))
    assert symbol and symbol.qualified_name == "tasks.nav.priority"
    for offset in range(text.index(":")):
        assert result.find_definition_at(position(offset)) is symbol
    assert result.find_definition_at(position(text.rindex("."))) is None
    assert result.find_definition_at(position(text.rindex("priority"))) is symbol
    (reference,) = result.find_references_of(position(0))
    assert reference.span.start == position(text.rindex("priority"))

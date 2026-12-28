"""Navigate bindings using exact occurrence ranges in one analysis snapshot."""

import re
from dataclasses import replace

import pytest

from lclang.lang import (
    SourceIndex,
    SourceName,
    SourceOrigin,
    SourceSpan,
    parse_expression,
    parse_expression_tolerant,
)
from lclang.lang.analysis.scope_resolution import index_expression
from lclang.lang.analysis.symbol_navigation import SymbolNavigation, build_navigation
from lclang.lang.analysis.symbols import UNKNOWN, Reference, Symbol
from lclang.lang.engine.lexer.source_tokens import scan_source_tokens
from lclang.lang.types import TypeBinding, TypeDescriptor, TypeEnvironment


def build_expression_navigation(text: str, *, revision: str = "") -> SymbolNavigation:
    """Resolve lexical scopes and a host variable with no physical declaration."""
    root = parse_expression(text)
    environment = TypeEnvironment()
    environment.define_variable("x", TypeDescriptor("named", name="int"), description="Host input")
    source = scan_source_tokens(text, origin=root.span.origin, revision=revision)
    scope = index_expression(root, source=source, environment=environment.freeze())
    return build_navigation(scope.symbols, scope.references)


@pytest.mark.parametrize(
    ("text", "bindings", "uses", "external"),
    (
        ("(x=x) -> (x, ((x=x) -> x), x)", (0, 3), ((2, 4, 6), (5,)), (1,)),
        ("[x for x in x if x]", (1,), ((0, 3),), (2,)),
        ("(with x as x: x), x", (1,), ((2,),), (0, 3)),
        ("try: x except Error(x) as x: x finally: x", (2,), ((3,),), (0, 1, 4)),
    ),
)
def test_same_spelling_resolves_to_the_correct_scope(
    text: str,
    bindings: tuple[int, ...],
    uses: tuple[tuple[int, ...], ...],
    external: tuple[int, ...],
) -> None:
    """Keep shadowed names, default arguments and comprehension iterables distinct."""
    offsets = tuple(match.start() for match in re.finditer(r"\bx\b", text))
    navigation = build_expression_navigation(text)
    for binding, local in zip(bindings, uses, strict=True):
        start = offsets[binding]
        declaration = navigation.find_definition_at(start)
        assert declaration and declaration.span and declaration.span.start.offset == start
        references = navigation.find_references_of(start)
        assert [r.span.start.offset for r in references] == [offsets[i] for i in local]
        for use in local:
            assert navigation.find_definition_at(offsets[use]) is declaration
            assert navigation.find_references_of(offsets[use]) is references
    for use in external:
        host = navigation.find_definition_at(offsets[use])
        assert host and host.document_id is None and host.span is None
        assert host.name == "x" and host.description == "Host input"
        assert host.type == TypeDescriptor("named", name="int")
        matches = navigation.find_references_of(offsets[use])
        assert [r.span.start.offset for r in matches] == [offsets[i] for i in external]
        assert all(r.symbol_id == host.symbol_id for r in matches)


def test_half_open_identifier_ranges_exclude_separators_and_unresolved_names() -> None:
    """Return no targets for punctuation, unknown identifiers or the document end."""
    text = '  (业务日, unused) -> (f"😀{业务日}", missing, missing)'
    navigation = build_expression_navigation(text)
    declaration = text.index("业务日")
    target = navigation.find_definition_at(declaration + 2)
    assert target and target.name == "业务日"
    assert navigation.find_definition_at(text.rindex("业务日") + 1) is target
    assert navigation.find_references_of(text.index("unused")) == ()
    for offset in (
        0,
        declaration + 3,
        text.index("😀"),
        text.index("missing"),
        text.rindex("missing"),
        len(text),
    ):
        assert navigation.find_definition_at(offset) is None
        assert navigation.find_references_of(offset) == ()


def test_catalog_location_is_a_destination_outside_the_current_document() -> None:
    """Jump to a declared host span without treating it as a token in the draft."""
    declaration = parse_expression("host")
    environment = TypeEnvironment()
    environment.define_binding(
        TypeBinding("host", TypeDescriptor("named", name="str"), span=declaration.span)
    )
    text = "  (host, host)"
    root = parse_expression(text)
    scope = index_expression(
        root,
        source=scan_source_tokens(text, origin=root.span.origin),
        environment=environment.freeze(),
    )
    navigation = build_navigation(scope.symbols, scope.references)
    assert navigation.find_definition_at(0) is None
    symbol = navigation.find_definition_at(text.index("host"))
    assert symbol and symbol.document_id is None and symbol.span == declaration.span
    assert symbol.span and symbol.span.snapshot is None
    assert navigation.find_references_of(text.rindex("host")) == scope.references


def test_member_identity_and_document_instance_are_independent_of_names() -> None:
    """Keep aliases of the same physical revision separate while joining cross-file uses."""
    source = SourceIndex("unit.value")
    origin = SourceOrigin(SourceName("shared.lclcfg"))
    span = SourceSpan(origin, source.get_position_at(5), source.get_position_at(10))
    first = Symbol(17, "value", "left.value", "definition", UNKNOWN, 1, span)
    second = replace(first, symbol_id=9, qualified_name="right.value", document_id=2)
    left = Reference(0, span, "value", "member", first.symbol_id)
    right = replace(
        left,
        span=SourceSpan(origin, source.get_position_at(0), source.get_position_at(4)),
        symbol_id=second.symbol_id,
    )
    local = replace(right, document_id=2)
    navigation = build_navigation((second, first), (local, left, right))
    assert navigation.find_definition_at(5) is first
    assert navigation.find_definition_at(1) is second
    assert navigation.find_definition_at(5, document_id=1) is first
    assert navigation.find_definition_at(5, document_id=2) is second
    assert navigation.find_references_of(5, document_id=1) == (left,)
    assert navigation.find_references_of(5, document_id=2) == (right, local)
    assert not navigation.find_references_of(1, document_id=1)


def test_business_argument_is_source_context_without_a_symbol_reference() -> None:
    """Expose the original string and method ranges without guessing a task identity."""
    text = '(publish_prices) -> dep.task("publish_prices")'
    cursor = text.rindex("prices")
    result = parse_expression_tolerant(text)
    context = result.get_context_at(result.source.get_position_at(cursor))
    assert context and context.callee_span and context.argument_index == 0
    assert text[context.callee_span.start.offset : context.callee_span.end.offset] == "dep.task"
    (argument,) = context.argument_spans
    assert text[argument.start.offset : argument.end.offset] == '"publish_prices"'
    navigation = build_expression_navigation(text)
    assert navigation.find_definition_at(cursor) is None
    assert not navigation.find_references_of(text.index("publish_prices"))


def test_reanalysis_never_changes_navigation_for_an_older_snapshot() -> None:
    """Equal numeric IDs and offsets in two drafts are local to their respective snapshots."""
    old = build_expression_navigation("(a) -> (a, a)", revision="one")
    updated = build_expression_navigation("(b) -> (b, x)", revision="two")
    newer = updated.find_definition_at(8)
    assert newer and newer.name == "b"
    assert len(updated.find_references_of(1)) == 1
    earlier = old.find_definition_at(8)
    assert earlier and earlier.name == "a"
    assert len(old.find_references_of(1)) == 2

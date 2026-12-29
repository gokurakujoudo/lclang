"""Match typed configuration headers and public scalar suggestions."""

import pytest

from lclang.config import parse_config
from lclang.config.tolerant_parser import parse_config_tolerant
from lclang.lang.analysis.analysis_options import AnalysisOptions
from lclang.lang.analysis.completions import Cursor, find_cursor, get_completions
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.query_index import FieldHint, QueryBuilder, QueryIndex, QuerySettings
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.type_compatibility import make_named
from lclang.lang.engine.parser.tolerant_parse_result import get_source_tokens

TEXT = make_named("str")
INTEGER = make_named("int")


def find_field_cursor(marked: str, alias: str = "") -> tuple[QueryIndex, Cursor]:
    """Select a header or value position in one isolated configuration revision."""
    original = marked.replace("¦", "")
    syntax = parse_config_tolerant(original)
    resolver = ScopeResolver(get_source_tokens(syntax), 0, None, None, None, None)
    resolver.select_bindings({})
    fields = (
        FieldHint("tasks.*.priority", INTEGER, "Fallback."),
        FieldHint("tasks.nav.priority", TEXT, "Registered choice.", ("high", "low"), "low"),
        FieldHint("tasks.*.argv", TEXT),
        FieldHint("defaults.mode", TEXT),
    )
    state = InferenceState(resolver.freeze(()), {}, AnalysisOptions())
    index = QueryBuilder(state).freeze_document(0, QuerySettings(alias=alias, fields=fields))
    cursor = find_cursor(index, syntax, syntax.source.get_position_at(marked.index("¦")))
    assert cursor
    return index, cursor


def test_exact_rule_overrides_wildcard_and_preserves_metadata() -> None:
    """Use one field hint even when its path also matches a wildcard."""
    index, cursor = find_field_cursor("tasks.nav.¦")
    candidates = {c.label: c for c in get_completions(index, cursor)}
    assert set(candidates) == {"priority", "argv"}
    assert candidates["priority"].type == TEXT
    assert "Registered choice." in candidates["priority"].description
    assert "low" in candidates["priority"].description


def test_prefix_replacement_in_a_complete_header() -> None:
    """Do not confuse the path before a colon with a member in the value."""
    index, cursor = find_field_cursor("tasks.prices.pr¦iority: 42")
    (candidate,) = get_completions(index, cursor)
    assert candidate.label == "priority" and candidate.type == INTEGER
    span = candidate.replacement_span
    assert (span.start.offset, span.end.offset) == (13, 21)


def test_dynamic_names_and_aliases_do_not_insert_a_wildcard() -> None:
    """List concrete segments only, with the import prefix already applied."""
    index, cursor = find_field_cursor("tasks.¦")
    assert [c.label for c in get_completions(index, cursor)] == ["nav"]
    index, cursor = find_field_cursor("na¦", "tasks")
    (candidate,) = get_completions(index, cursor)
    assert candidate.label == "nav" and candidate.kind == "namespace"


def test_public_field_values_are_lcl_literals() -> None:
    """Offer explicit allowed values and never insert a display-only default."""
    index, cursor = find_field_cursor("tasks.nav.priority: ¦")
    assert cursor.context.expected_type == TEXT
    assert [c.insert_text for c in get_completions(index, cursor)] == ["'high'", "'low'"]
    index, cursor = find_field_cursor("priority: ¦", "tasks.nav")
    assert cursor.context.expected_type == TEXT
    assert len(get_completions(index, cursor)) == 2


def test_unknown_path_and_nested_call_keep_separate_expectations() -> None:
    """Do not apply the assignment's expected type to an unknown function parameter."""
    for source in ("tasks.nav.priority: f(¦", "tasks.nav.unknown: ¦"):
        index, cursor = find_field_cursor(source)
        assert cursor.context.expected_type is None
        assert not get_completions(index, cursor)


def test_edit_locations_retain_no_source_snapshot() -> None:
    """A field edit must not carry the preceding private definition's source."""
    index, cursor = find_field_cursor("credentials!: 'private-token'\n\ntasks.nav.¦")
    candidates = get_completions(index, cursor)
    assert candidates
    assert all(
        c.replacement_span.snapshot is None and c.replacement_span.start.line == 3
        for c in candidates
    )


@pytest.mark.parametrize(
    "value", ["'hi¦'", '"h¦i"', "12¦3", "Tr¦ue", "-1¦2", "+ 1¦2", "--1¦2", "'open¦", '"op¦en']
)
def test_registered_literals_replace_the_entire_scalar(value: str) -> None:
    """Applying a literal suggestion never produces nested quotes or split numbers."""
    marked = "tasks.nav.priority: " + value
    index, cursor = find_field_cursor(marked)
    first = get_completions(index, cursor)[0]
    original = marked.replace("¦", "")
    span = first.replacement_span
    edited = original[: span.start.offset] + first.insert_text + original[span.end.offset :]
    assert edited == "tasks.nav.priority: 'high'"
    assert parse_config(edited).declarations


def test_field_value_preserves_an_unrelated_unary_operator() -> None:
    """The logical negation outside a scalar is independent of its sign."""
    index, cursor = find_field_cursor("tasks.nav.priority: not Tr¦ue")
    first = get_completions(index, cursor)[0]
    assert first.replacement_span.start.offset == len("tasks.nav.priority: not ")

"""Query immutable analysis evidence across complete and unfinished calls."""

from dataclasses import replace

import pytest

from lclang.lang import parse_expression_tolerant
from lclang.lang.analysis.analysis_document import TypedExpression
from lclang.lang.analysis.analysis_options import AnalysisOptions
from lclang.lang.analysis.completions import Cursor, find_cursor, get_completions
from lclang.lang.analysis.fragment_scopes import infer_fragments, visit_fragments
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.query_index import QueryIndex, freeze_query_index
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.type_compatibility import NONE, UNKNOWN, make_named, make_union
from lclang.lang.engine.parser.tolerant_parse_result import (
    get_expression_fragments,
    get_source_tokens,
)
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeBinding,
    TypeDescriptor,
    TypeEnvironment,
)

TEXT = make_named("str")
INTEGER = make_named("int")
STATE = TypeDescriptor("enum", name="TaskState")
STATE_CLASS = TypeDescriptor("class", name="TaskState")
OTHER = TypeDescriptor("enum", name="StateGroup")
REQUIRED = make_union((STATE, OTHER))
PRICE = TypeDescriptor("instance", name="Price")


def make_catalog() -> TypeEnvironment:
    """Declare enum members, methods and overloads without runtime values."""
    env = TypeEnvironment()
    for name, value, members in (
        ("TaskState", STATE, ("SUCCESS", "ERROR")),
        ("StateGroup", OTHER, ("SUCCESS", "FAILURE")),
    ):
        env.define_enum(
            name, members=tuple(MemberSpec(key, value, kind="enum_member") for key in members)
        )
    call = TypeDescriptor(
        "callable", signatures=(CallableSignature((ParameterSpec("required", REQUIRED),), PRICE),)
    )
    env.define_class(
        "Price",
        members=(
            MemberSpec("require", call, kind="method", description="Check a dependency."),
            MemberSpec("&", call, kind="operator"),
        ),
    )
    env.define_variable("prices", PRICE)
    env.define_variable("value", TEXT)
    env.define_variable("mixed", make_union((STATE, OTHER, NONE)))
    env.define_variable("opaque", UNKNOWN)
    env.define_variable("tasks.nav.item", TEXT)
    env.define_variable("tasks.nav.limit", INTEGER)
    env.define_binding(TypeBinding("secret", TEXT, masked=True))
    env.define_function(
        "pack",
        signatures=(
            CallableSignature((ParameterSpec("args", INTEGER, kind="var_positional"),), TEXT),
        ),
    )
    env.define_function(
        "calc",
        signatures=(
            CallableSignature(
                (
                    ParameterSpec("value", TEXT),
                    ParameterSpec("offset", INTEGER, kind="keyword_only", required=False),
                ),
                TEXT,
            ),
        ),
    )
    env.define_function(
        "convert",
        signatures=tuple(
            CallableSignature(
                (
                    ParameterSpec("item", first, kind="positional_only"),
                    ParameterSpec("default", second),
                ),
                second,
            )
            for first, second in ((TEXT, INTEGER), (INTEGER, TEXT))
        ),
    )
    return env


def query(marked: str, *, document_id: int = 0) -> tuple[QueryIndex, Cursor | None]:
    """Freeze the supplied revision, then discard all mutable inference tables."""
    text = marked.replace("¦", "")
    position = marked.index("¦")
    result = parse_expression_tolerant(text)
    frozen = make_catalog().freeze()
    resolver = ScopeResolver(get_source_tokens(result), document_id, frozen, None, None, None)
    resolver.select_bindings({})
    roots = get_expression_fragments(result)
    iterations = visit_fragments(resolver, result, roots)
    state = InferenceState(resolver.freeze(roots), frozen.declarations, AnalysisOptions())
    infer_fragments(state, roots, iterations)
    expressions = dict(state.expressions)
    expressions[-1] = TypedExpression(document_id + 1, result.document.span, UNKNOWN)
    index = freeze_query_index(
        state.scope,
        state.symbols,
        frozen.declarations,
        expressions,
        state.expected_types,
        state.calls,
        document_id=document_id,
    )
    expressions.clear()
    state.expected_types.clear()
    state.calls.clear()
    state.symbols.clear()
    return index, find_cursor(index, result, result.source.get_position_at(position))


def test_incomplete_enum_argument_keeps_context_and_only_its_members() -> None:
    """Use recovered fragments for both the member receiver and enclosing signature."""
    index, cursor = query("prices.require(TaskState.¦")
    assert cursor is not None
    context = cursor.context
    assert context.receiver_type == STATE_CLASS and context.expected_type == REQUIRED
    assert context.signature is not None
    assert (context.signature.active_signature, context.signature.argument_index) == (0, 0)
    assert [item.label for item in get_completions(index, cursor)] == ["SUCCESS", "ERROR"]
    assert all(item.type == STATE for item in get_completions(index, cursor))


def test_enum_class_and_member_have_different_types_even_with_partial_evidence() -> None:
    """Completing the class name inserts a namespace, while its members are values."""
    index, cursor = query("TaskSt¦")
    (candidate,) = get_completions(index, cursor)
    assert candidate.label == "TaskState" and candidate.type == STATE_CLASS
    syntax = parse_expression_tolerant("TaskState.")
    partial = replace(index, types={})
    resolved = find_cursor(partial, syntax, syntax.document.span.end)
    assert resolved and resolved.context.receiver_type == STATE_CLASS
    assert [item.type for item in get_completions(partial, resolved)] == [STATE, STATE]


@pytest.mark.parametrize("text", ["prices.req¦", "prices.r¦eq", "prices.¦req"])
def test_member_replacement_uses_the_whole_identifier_only(text: str) -> None:
    """Replace a partial member even when the cursor is in the middle."""
    index, cursor = query(text)
    (candidate,) = get_completions(index, cursor)
    assert candidate.label == candidate.insert_text == "require"
    assert candidate.kind == "method" and candidate.description == "Check a dependency."
    assert (candidate.replacement_span.start.offset, candidate.replacement_span.end.offset) == (
        7,
        10,
    )


@pytest.mark.parametrize(
    ("text", "labels"),
    [
        ("mixed?.¦", ["SUCCESS"]),
        ("opaque.¦", []),
        ("value.¦", []),
        ("tasks.nav.¦", ["item", "limit"]),
        ("(tasks)->tasks.nav.¦", []),
        ("TaskState.S¦", ["SUCCESS"]),
    ],
)
def test_member_alternatives_and_visible_paths(text: str, labels: list[str]) -> None:
    """Offer only members safe across alternatives and avoid shadowed globals."""
    index, cursor = query(text)
    assert [c.label for c in get_completions(index, cursor)] == labels


def test_visible_symbols_and_document_ids() -> None:
    """Prefer same-document lexical scope over host and masked bindings."""
    index, cursor = query("(value)->valu¦e", document_id=4)
    assert cursor is not None and index.document_id == 4
    (candidate,) = get_completions(index, cursor)
    assert candidate.kind == "parameter"
    assert candidate.type == UNKNOWN
    assert all(s.name != "secret" for s in cursor.context.visible_symbols)


@pytest.mark.parametrize(
    ("text", "available"),
    [
        ("calc(¦", ["value=", "offset="]),
        ('calc("x", ¦', ["offset="]),
        ('calc("x", ¦)', ["offset="]),
        ('calc(value="x", ¦', ["offset="]),
        ("calc(offset=1, ¦", ["value="]),
        ('calc(value="x",offset=¦', []),
        ("calc(offset=1, value=¦value)", []),
    ],
)
def test_exclude_supplied_parameters_from_keyword_suggestions(
    text: str, available: list[str]
) -> None:
    """Never repeat positional or keyword bindings when recommending argument names."""
    index, cursor = query(text)
    assert [
        c.insert_text for c in get_completions(index, cursor) if c.kind == "keyword"
    ] == available


@pytest.mark.parametrize(
    ("text", "active", "expected"),
    [
        ('convert("x",¦', 0, INTEGER),
        ("convert(1,¦", 1, TEXT),
        ("convert(opaque,¦", None, make_union((INTEGER, TEXT))),
        ('convert(1,"x"¦)', 1, TEXT),
        ("convert(¦", None, make_union((TEXT, INTEGER))),
    ],
)
def test_signature_selection_for_finished_and_partial_calls(
    text: str, active: int | None, expected: TypeDescriptor
) -> None:
    """Retain all overloads and select the one matching completed arguments."""
    _, cursor = query(text)
    assert cursor is not None
    signature = cursor.context.signature
    assert signature and len(signature.signatures) == 2
    assert signature.active_signature == active
    assert cursor.context.expected_type == expected


def test_comment_has_no_editor_context() -> None:
    """Suppress all suggestions inside an expression comment."""
    index, cursor = query("prices # note¦")
    assert cursor is None and not get_completions(index, cursor)


def test_unresolved_calls_and_empty_evidence() -> None:
    """Unknown callees cannot fabricate a signature or an expected argument type."""
    for source in ("opaque(¦", "value(¦)"):
        _, cursor = query(source)
        assert cursor and cursor.context.signature is None
    index, cursor = query("prices.¦")
    assert cursor
    assert index.get_visible(0)
    no_types = replace(index, types={})
    syntax = parse_expression_tolerant("prices.")
    found = find_cursor(no_types, syntax, syntax.document.span.end)
    assert found and found.context.receiver_type == PRICE
    call = parse_expression_tolerant("calc(")
    unresolved = find_cursor(no_types, call, call.document.span.end)
    assert unresolved and unresolved.context.signature is None


def test_unfinished_arrow_shadows_globals_only_inside_its_body() -> None:
    """Keep the host binding visible in the default and hide it after the arrow."""
    index, cursor = query("(value=value, *extra)->val¦ue.")
    assert cursor
    assert {s.name for s in cursor.context.visible_symbols if s.kind == "parameter"} == {
        "value",
        "extra",
    }
    assert "value" in [s.name for s in index.get_visible(9) if s.kind == "variable"]
    without_types = replace(index, types={})
    missing = parse_expression_tolerant("missing.")
    unknown = find_cursor(without_types, missing, missing.document.span.end)
    assert unknown and not get_completions(without_types, unknown)


@pytest.mark.parametrize(
    "source",
    [
        "[v.¦ for v in [prices]]",
        "[v for v in [prices] if v.¦",
        "[v for row in [[prices]] for v in row if v.¦]",
        "((value)->[value for value in [prices] if value.¦",
    ],
)
def test_comprehension_item_supplies_member_completions(source: str) -> None:
    """Infer loop targets from complete inputs before checking the head and filters."""
    index, cursor = query(source)
    assert cursor and cursor.context.receiver_type == PRICE
    assert [item.label for item in get_completions(index, cursor)] == ["require"]
    assert any(symbol.kind == "comprehension" for symbol in cursor.context.visible_symbols)


def test_imported_root_is_visible_inside_a_partial_loop_source() -> None:
    """A namespace alias supplies the input to the local loop."""
    syntax = parse_expression_tolerant("[row for row in items")
    resolver = ScopeResolver(get_source_tokens(syntax), 4, None, None, 0, None)
    items = resolver.add_symbol(
        "imported.items",
        "definition",
        None,
        annotation=TypeDescriptor("generic", name="list", args=(PRICE,)),
    )
    resolver.select_bindings({"imported.items": items})
    roots = get_expression_fragments(syntax)
    iterations = visit_fragments(resolver, syntax, roots, outer={"items": items})
    state = InferenceState(resolver.freeze(roots), {}, AnalysisOptions())
    infer_fragments(state, roots, iterations)
    assert not state.diagnostics and state.read(roots[0]) == PRICE
    assert state.scope.resolve_node(roots[-1]) == items


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("pack(1,¦", INTEGER),
        ("calc(*opaque,¦", None),
        ("calc(wrong=¦", None),
        ('calc("x",1,¦', None),
    ],
)
def test_partial_call_slot_after_variadics_or_binding_errors(
    source: str, expected: TypeDescriptor | None
) -> None:
    """Keep signature help after a rejected argument without inventing a slot."""
    _, cursor = query(source)
    assert cursor and cursor.context.signature is not None
    assert cursor.context.expected_type == expected

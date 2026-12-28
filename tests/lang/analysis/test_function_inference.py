"""Check inference for inline arrows without invoking expressions or defaults."""

from datetime import date

from lclang.lang import parse_expression
from lclang.lang.analysis import analyze_expression
from lclang.lang.analysis.analysis_options import AnalysisOptions
from lclang.lang.analysis.function_inference import MAX_TYPE_SIZE, fits_budget, prepare_functions
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.scope_resolution import index_expression
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_generic, make_named, make_union
from lclang.lang.engine.lexer.source_tokens import scan_source_tokens
from lclang.lang.stdlib import get_standard_types
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
)

INTEGER = make_named("int")
TEXT = make_named("str")
DATE = make_named("date")
BOOLEAN = make_named("bool")
CALENDAR = TypeDescriptor("instance", name="BDCalendar")


def get_state(text: str, environment: TypeEnvironment | None = None) -> InferenceState:
    """Solve an expression in a frozen catalog, leaving diagnostics to the main pass."""
    standard = get_standard_types()
    host = (environment or TypeEnvironment()).freeze()
    root = parse_expression(text)
    tokens = scan_source_tokens(text, origin=root.span.origin)
    scope = index_expression(root, source=tokens, environment=host, standard_types=standard)
    state = InferenceState(scope, {**standard.declarations, **host.declarations}, AnalysisOptions())
    assert prepare_functions(state, scope.roots, {}) == ()
    assert state.diagnostics == []
    assert state.references == dict(scope.node_references)
    return state


def get_signature(text: str, environment: TypeEnvironment | None = None) -> CallableSignature:
    """Read the only arrow's final signature."""
    state = get_state(text, environment)
    (value,) = state.expressions.values()
    (signature,) = value.type.signatures
    return signature


def test_skip_solver_without_arrows() -> None:
    """Leave ordinary expression inference unchanged."""
    assert not get_state("1 + 2").expressions


def test_expression_analysis_publishes_an_inline_arrow_and_its_result() -> None:
    """The public entry point publishes signatures and argument and body types."""
    source = "((x)->[x])(7)"
    result = analyze_expression(source)
    assert not result.diagnostics
    assert result.expression_types[0].type == make_generic("list", INTEGER)
    symbols = [s for s in result.symbols if s.kind == "parameter"]
    assert [s.type for s in symbols] == [INTEGER]
    location = result.documents[0].syntax.source.get_position_at(source.rindex("x"))
    assert result.get_type_at(location) == INTEGER


def test_expression_analysis_types_a_calendar_from_its_member() -> None:
    """Use the declared signature of an unambiguous receiver."""
    result = analyze_expression("(cal,d)->cal.prev_bd(d)")
    assert not result.diagnostics
    (signature,) = result.expression_types[0].type.signatures
    assert [p.type for p in signature.parameters] == [CALENDAR, DATE]
    assert signature.return_type == DATE


def test_invalid_default_points_to_the_argument_in_the_definition() -> None:
    """Check the omitted argument against a declared requirement in the body."""
    source = '(day="today")->calendars.ALL_WEEKDAYS.prev_bd(day)'
    result = analyze_expression(source)
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191" and issue.severity == "error"
    assert issue.expected_type == "date" and issue.actual_type == "str"
    assert issue.span and source[issue.span.start.offset : issue.span.end.offset] == '"today"'


def test_recursive_default_check_uses_only_the_final_signature() -> None:
    """A nested or defaulted function can itself be the default expression."""
    result = analyze_expression("((x=(y->y))->x(2))()")
    assert not result.diagnostics
    assert result.expression_types[0].type == INTEGER


def test_unique_receiver_propagates_declared_argument_and_return() -> None:
    """Infer a calendar from the member and a day from its method signature."""
    signature = get_signature("(cal,d)->cal.prev_bd(d)")
    assert tuple(p.type for p in signature.parameters) == (CALENDAR, DATE)
    assert signature.return_type == DATE


def test_ambiguous_receiver_waits_for_call_site() -> None:
    """Use known evidence to distinguish two declarations that expose the same method."""
    environment = TypeEnvironment()
    method = TypeDescriptor(
        "callable", signatures=(CallableSignature((ParameterSpec("d", INTEGER),), TEXT),)
    )
    environment.define_class("Other", members=(MemberSpec("prev_bd", method, kind="method"),))
    other = TypeDescriptor("instance", name="Other")
    environment.define_variable("custom", other)
    expression = "(cal,d)->cal.prev_bd(d)"
    ambiguous = get_signature(expression, environment)
    assert tuple(p.type for p in ambiguous.parameters) == (UNKNOWN, UNKNOWN)
    assert ambiguous.return_type == UNKNOWN
    specific = get_signature(f"({expression})(custom, 1)", environment)
    assert tuple(p.type for p in specific.parameters) == (other, INTEGER)
    assert specific.return_type == TEXT


def test_defaults_use_outer_scope_and_preserve_optional_parameters() -> None:
    """Read names and known function results without calling a default expression."""
    events: list[str] = []

    def today() -> date:
        events.append("today")
        return date(2026, 12, 15)

    environment = TypeEnvironment()
    environment.define_variable("x", TEXT)
    environment.define_function("today", today)
    signature = get_signature("((x=today(),y=x)->(x,y))(1)", environment)
    first, second = signature.parameters
    assert first.type == make_union((DATE, INTEGER))
    assert second.type == TEXT
    assert not first.required and not second.required
    assert signature.return_type == make_generic("tuple", first.type, TEXT)
    assert events == []


def test_shadowed_local_names_remain_distinct() -> None:
    """Propagate observations across closures by declaration instead of spelling."""
    state = get_state('((x)->((x, y=x)->(x,y))("a"))(1)')
    parameters = [s.type for s in state.symbols if s.kind == "parameter"]
    assert parameters == [INTEGER, TEXT, INTEGER]
    expected = make_generic("tuple", TEXT, INTEGER)
    assert all(t.type.signatures[0].return_type == expected for t in state.expressions.values())


def test_variadics_pack_locally_but_accept_individual_arguments() -> None:
    """Distinguish signature item types from the tuple and dictionary in the body."""
    signature = get_signature(
        '((x,*args,y=False,**kw)->(x,args,y,kw))(*[1,2,3],y=True,**{"tag":"a"})'
    )
    assert [(p.kind, p.type, p.required) for p in signature.parameters] == [
        ("positional_or_keyword", INTEGER, True),
        ("var_positional", INTEGER, False),
        ("keyword_only", BOOLEAN, False),
        ("var_keyword", TEXT, False),
    ]
    assert signature.return_type == make_generic(
        "tuple",
        INTEGER,
        make_generic("tuple", INTEGER, make_named("Ellipsis")),
        BOOLEAN,
        make_generic("dict", TEXT, TEXT),
    )


def test_callback_requirement_supplies_parameter() -> None:
    """Use a host callback contract to type an inline predicate before it runs."""
    signature = get_signature(
        'calendars.def_functional_calendar("X", day -> calendars.DayType.Holiday)'
    )
    assert signature.parameters[0].type == DATE
    assert signature.return_type == TypeDescriptor("enum", name="calendars.DayType")


def test_unique_overload_constrains_the_argument_after_arity_selection() -> None:
    """A different number of arguments rules out the other declared overload."""
    env = TypeEnvironment()
    env.define_function(
        "choose",
        signatures=(
            CallableSignature((ParameterSpec("day", DATE),), BOOLEAN),
            CallableSignature((ParameterSpec("a", INTEGER), ParameterSpec("b", INTEGER)), INTEGER),
        ),
    )
    signature = get_signature("x->choose(x)", env)
    assert signature.parameters[0].type == DATE
    assert signature.return_type == BOOLEAN


def test_callback_keyword_contract_uses_names_and_ignores_unrelated_defaults() -> None:
    """A host keyword never binds to an unrelated optional positional parameter."""
    env = TypeEnvironment()
    contract = CallableSignature((ParameterSpec("day", DATE, kind="keyword_only"),), DATE)
    handler = TypeDescriptor("callable", signatures=(contract,))
    env.define_function(
        "schedule", signatures=(CallableSignature((ParameterSpec("handler", handler),), DATE),)
    )
    signature = get_signature("schedule((unused=0,*items,day)->day)", env)
    assert [p.type for p in signature.parameters] == [INTEGER, UNKNOWN, DATE]
    assert signature.return_type == DATE
    rejected = analyze_expression("schedule(wrong->wrong)", environment=env.freeze())
    (issue,) = rejected.diagnostics
    assert issue.code == "LCL152191"
    assert [s.type for s in rejected.symbols if s.kind == "parameter"] == [UNKNOWN]


def test_variadic_parameter_used_as_a_packed_collection() -> None:
    """The host's Sized requirement applies to the packed tuple, not each argument."""
    signature = get_signature("((*args)->len(args))(1,2)")
    assert signature.parameters[0].type == INTEGER
    assert signature.return_type == INTEGER


def test_default_projection_does_not_require_an_explicit_argument() -> None:
    """Preserve type evidence from an omitted default."""
    signature = get_signature("((x=42)->x)()")
    assert signature.parameters[0].type == signature.return_type == INTEGER


def test_invalid_binding_does_not_contribute_observations() -> None:
    """Ignore a call with the wrong arity even if one argument matched a parameter."""
    signature = get_signature("((x,y)->[x,y])(1)")
    assert [p.type for p in signature.parameters] == [UNKNOWN, UNKNOWN]
    assert signature.return_type == make_generic("list", UNKNOWN)


def test_comprehension_uses_its_iterable_after_parameter_updates() -> None:
    """Visit comprehension targets before elements after learning a list type."""
    signature = get_signature('((items)->[item for item in items])(["a","b"])')
    assert signature.parameters[0].type == make_generic("list", TEXT)
    assert signature.return_type == make_generic("list", TEXT)


def test_budget_measures_expanded_size_including_callable_types() -> None:
    """Count nested descriptor occurrences, including repeated references."""
    within = make_generic("tuple", *([INTEGER] * (MAX_TYPE_SIZE - 1)))
    assert fits_budget(within)
    nested = TypeDescriptor("callable", signatures=(CallableSignature((), within),))
    assert not fits_budget(nested)

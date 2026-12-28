"""Combine simultaneous type requirements without confusing them with separate calls."""

import pytest

from lclang.lang.analysis import analyze_expression
from lclang.lang.analysis.parameter_evidence import combine_requirements
from lclang.lang.analysis.type_compatibility import (
    NONE,
    UNKNOWN,
    make_generic,
    make_named,
    make_union,
)
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
)

INTEGER = make_named("int")
FLOAT = make_named("float")
TEXT = make_named("str")
OPTIONAL_INTEGER = make_union((INTEGER, NONE))


def check_body(first: TypeDescriptor, second: TypeDescriptor) -> TypeEnvironment:
    """Declare host requirements without running any Python function."""
    env = TypeEnvironment()
    for name, value in (("first", first), ("second", second)):
        signature = CallableSignature((ParameterSpec("value", value),), INTEGER)
        env.define_function(name, signatures=(signature,))
    return env


@pytest.mark.parametrize(
    ("first", "second", "argument", "required"),
    (
        (OPTIONAL_INTEGER, INTEGER, "1", INTEGER),
        (INTEGER, OPTIONAL_INTEGER, "1", INTEGER),
        (make_union((TEXT, NONE)), TEXT, '"a"', TEXT),
        (FLOAT, INTEGER, "1", INTEGER),
        (INTEGER, FLOAT, "1", INTEGER),
        (OPTIONAL_INTEGER, make_union((INTEGER, TEXT)), "1", INTEGER),
        (
            make_generic("Sequence", FLOAT),
            make_generic("list", INTEGER),
            "[1]",
            make_generic("list", INTEGER),
        ),
        (
            TypeDescriptor("literal", literals=(1, 2)),
            TypeDescriptor("literal", literals=(2, 3)),
            "2",
            TypeDescriptor("literal", literals=(2,)),
        ),
    ),
)
@pytest.mark.parametrize("use_default", [False, True])
def test_simultaneous_requirements_apply_to_each_input(
    first: TypeDescriptor,
    second: TypeDescriptor,
    argument: str,
    required: TypeDescriptor,
    use_default: bool,
) -> None:
    """A single supplied or omitted value must be legal at both calls in the body."""
    host = check_body(first, second).freeze()
    parameter, supplied = (f"x={argument}", "") if use_default else ("x", argument)
    source = f"(({parameter})->(first(x),second(x)))({supplied})"
    result = analyze_expression(source, environment=host)
    assert not result.diagnostics
    assert result.expression_types[0].type == make_generic("tuple", INTEGER, INTEGER)
    assert [s.type for s in result.symbols if s.kind == "parameter"] == [required]


@pytest.mark.parametrize(
    "source", ["((x)->(first(x),second(x)))(None)", "((x=None)->(first(x),second(x)))()"]
)
def test_invalid_argument_or_default_is_reported_at_the_supplied_value(source: str) -> None:
    """Point to the bad value once instead of blaming the stricter call inside the body."""
    result = analyze_expression(source, environment=check_body(OPTIONAL_INTEGER, INTEGER).freeze())
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191" and issue.span is not None
    assert source[issue.span.start.offset : issue.span.end.offset] == "None"
    assert issue.expected_type == "int" and issue.actual_type == "None"


def test_disjoint_requirements_retain_errors_inside_the_body() -> None:
    """A pair of incompatible declarations must not silently accept every input."""
    result = analyze_expression(
        "x->(first(x),second(x))", environment=check_body(INTEGER, TEXT).freeze()
    )
    assert [issue.code for issue in result.diagnostics] == ["LCL152191", "LCL152191"]
    assert [issue.expected_type for issue in result.diagnostics] == ["int", "str"]


def test_type_variables_do_not_dilute_concrete_requirements() -> None:
    """Keep the definite requirement when another signature has an open type."""
    assert combine_requirements((TypeDescriptor("typevar", name="T"), INTEGER)) == INTEGER


@pytest.mark.parametrize("argument", ["1", "[1]", "None", '"market"'])
def test_unique_receiver_rejects_a_builtin_that_lacks_the_member(argument: str) -> None:
    """A bad argument must not replace the only viable declared calendar."""
    host = TypeEnvironment()
    host.define_variable("day", make_named("date"))
    source = f"((cal,d)->cal.prev_bd(d))({argument},day)"
    result = analyze_expression(source, environment=host.freeze())
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191" and issue.span is not None
    assert issue.expected_type == "BDCalendar"
    assert source[issue.span.start.offset : issue.span.end.offset] == argument
    assert result.expression_types[0].type == UNKNOWN


def test_unique_receiver_remains_a_hint_for_opaque_hosts_and_matching_builtins() -> None:
    """Only a known absence can rule out the observed receiver."""
    host = TypeEnvironment()
    host.define_class("Opaque", members=())
    opaque = TypeDescriptor("instance", name="Opaque")
    host.define_variable("item", opaque)
    host.define_class("Label", members=(MemberSpec("upper", TEXT),))
    for source, expected in (
        ("((cal)->cal.prev_bd)(item)", opaque),
        ('((text)->text.upper)("a")', TEXT),
        ("((cal)->cal?.prev_bd)(None)", NONE),
    ):
        result = analyze_expression(source, environment=host.freeze())
        assert not result.diagnostics
        assert [s.type for s in result.symbols if s.kind == "parameter"] == [expected]


@pytest.mark.parametrize(
    "source",
    [
        "((c)->c.prev_bd)(1)",
        "((c=1)->c.prev_bd)()",
        "((x)->((c)->c.prev_bd)(x))(1)",
    ],
)
def test_unknown_receiver_rejects_an_impossible_argument_without_guessing_a_class(
    source: str,
) -> None:
    """Preserve the structural requirement even without any compatible observations."""
    host = TypeEnvironment()
    host.define_class("Other", members=(MemberSpec("prev_bd", TEXT),))
    result = analyze_expression(source, environment=host.freeze())
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191" and issue.span
    assert issue.span.start.offset == source.index("1")
    assert issue.expected_type is None and issue.actual_type == "int"
    assert all(s.type == UNKNOWN for s in result.symbols if s.kind == "parameter")


def test_forwarded_safe_access_accepts_none_and_ignores_an_unrelated_argument() -> None:
    """Retain optional access through a wrapper and leave other inputs unconstrained."""
    result = analyze_expression('((a,b)->((c)->c?.prev_bd)(a))(None,"note")')
    assert not result.diagnostics
    assert result.expression_types[0].type == NONE
    assert [s.type for s in result.symbols if s.kind == "parameter"] == [NONE, TEXT, NONE]


def test_forwarded_members_do_not_duplicate_direct_constraints_or_invalid_calls() -> None:
    """Collect each required member once and ignore unbound calls during propagation."""
    host = TypeEnvironment()
    day = make_named("date")
    host.define_variable("day", day)
    source = "((x)->(x.prev_bd(day), ((y)->y.prev_bd(day))(x)))(calendars.ALL_WEEKDAYS)"
    result = analyze_expression(source, environment=host.freeze())
    assert not result.diagnostics
    assert result.expression_types[0].type == make_generic("tuple", day, day)
    missing = analyze_expression("((c,d)->c.prev_bd(d))()")
    assert [issue.code for issue in missing.diagnostics] == ["LCL152271", "LCL152271"]

"""Check overload ranking, generic substitution and exact error locations."""

import pytest

from lclang.lang.analysis.overload_resolution import resolve_call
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
    TypeDeclaration,
    TypeDescriptor,
)
from tests.lang.analysis.call_fixtures import (
    BOOLEAN,
    GROUP,
    INTEGER,
    REFERENCE,
    STATE,
    TEXT,
    VARIABLE,
    get_text,
    make_callback,
    make_signature,
    parse_call,
    read_type,
)

STATES = make_generic("list", STATE)
REQUIRED = make_union((STATE, GROUP, STATES))
DEPENDENCY = TypeDescriptor("instance", name="TaskDependency")
REQUIRE = CallableSignature((ParameterSpec("required", REQUIRED),), DEPENDENCY)
DECLARATIONS = {
    "TaskState": TypeDeclaration(
        "TaskState",
        "enum",
        members=(
            MemberSpec("SUCCESS", STATE, kind="enum_member", public_value="Success"),
            MemberSpec("ERROR", STATE, kind="enum_member"),
        ),
    ),
}


@pytest.mark.parametrize(
    "value",
    ["TaskState.SUCCESS", "StateGroup.SUCCESS", "[TaskState.ERROR,TaskState.FAILURE]", "[]"],
)
def test_accept_declared_enum_identities(value: str) -> None:
    """Retain the declared union for each permitted enum argument."""
    call = parse_call(f"prices.require({value})")
    result = resolve_call(call, (REQUIRE,), read_type, declarations=DECLARATIONS)
    assert result.return_type == DEPENDENCY
    assert result.matched_indices == (0,)
    assert result.active_signature == 0
    assert result.arguments[0].parameter.type == REQUIRED
    assert not result.issues


@pytest.mark.parametrize(
    ("value", "wrong", "expected", "actual"),
    [
        ('"Success"', '"Success"', REQUIRED, TEXT),
        ("123", "123", REQUIRED, INTEGER),
        ("[TaskState.ERROR, StateGroup.FAILURE]", "StateGroup.FAILURE", STATE, GROUP),
        ('["Success"]', '"Success"', STATE, TEXT),
    ],
)
def test_report_only_the_incompatible_argument_or_element(
    value: str, wrong: str, expected: TypeDescriptor, actual: TypeDescriptor
) -> None:
    """Locate bad members within displays while preserving argument context."""
    source = f"prices.require({value})"
    result = resolve_call(parse_call(source), (REQUIRE,), read_type, declarations=DECLARATIONS)
    (issue,) = result.issues
    assert get_text(source, issue.node) == wrong
    assert not issue.warning
    assert issue.kind == "argument_type_mismatch"
    assert issue.parameter_name == "required"
    assert (issue.expected, issue.actual) == (expected, actual)
    assert result.return_type == UNKNOWN
    assert result.active_signature is None


@pytest.mark.parametrize(
    ("value", "warning"),
    [
        ('"Success"', True),
        ('["Success"]', True),
        ('"SUCCESS"', False),
        ('"ERROR"', False),
        ('"SuccessGroup"', False),
        ("text", False),
        ("[StateGroup.SUCCESS]", False),
    ],
)
def test_weak_enums_require_published_literal_strings(value: str, warning: bool) -> None:
    """Warn only for public values explicitly attached to enum members."""
    result = resolve_call(
        parse_call(f"prices.require({value})"),
        (REQUIRE,),
        read_type,
        declarations=DECLARATIONS,
        strict_enums=False,
    )
    (issue,) = result.issues
    assert issue.warning is warning
    assert result.return_type == (DEPENDENCY if warning else UNKNOWN)


def test_no_signature_points_to_function() -> None:
    """Highlight the callee when there is no callable type."""
    call = parse_call("prices(1)")
    result = resolve_call(call, (), read_type)
    (issue,) = result.issues
    assert issue.kind == "not_callable" and issue.node is call.function
    assert result.return_type == UNKNOWN


def test_overloads_keep_unknown_ambiguous_and_reject_definite_failures() -> None:
    """Report one error for definite rejection and keep all equally good candidates."""
    choices = (make_signature(TEXT, BOOLEAN), make_signature(INTEGER, TEXT))
    result = resolve_call(parse_call("f(1)"), choices, read_type)
    assert result.return_type == TEXT
    assert result.matched_indices == (1,)
    assert result.active_signature == 1
    assert result.arguments[0].parameter.type == INTEGER

    uncertain = resolve_call(parse_call("f(dynamic)"), choices, read_type)
    assert uncertain.return_type == make_union((BOOLEAN, TEXT))
    assert uncertain.matched_indices == (0, 1)
    assert uncertain.active_signature is None
    assert not uncertain.issues

    source = "f(None)"
    failed = resolve_call(parse_call(source), choices, read_type)
    (issue,) = failed.issues
    assert issue.kind == "no_matching_overload"
    assert get_text(source, issue.node) == "None"
    assert issue.actual == NONE
    assert not failed.matched_indices


@pytest.mark.parametrize(
    ("source", "winner"),
    [('f("one")', 3), ('f("two")', 1), ("f(4)", 2)],
)
def test_overloads_prefer_literal_then_exact_then_generic(source: str, winner: int) -> None:
    """Choose the most specific matching overload independently of declaration order."""
    choices = (
        make_signature(VARIABLE, VARIABLE),
        make_signature(TEXT, BOOLEAN),
        make_signature(INTEGER, TEXT),
        make_signature(TypeDescriptor("literal", literals=("one",)), INTEGER),
    )
    result = resolve_call(parse_call(source), choices, read_type)
    assert result.active_signature == winner
    assert result.return_type == choices[winner].return_type


def test_generic_evidence_from_multiple_arguments_and_nested_result() -> None:
    """Combine argument evidence while leaving the original signature untouched."""
    values = make_generic("Iterable", VARIABLE)
    result_type = make_generic("dict", TEXT, VARIABLE)
    sig = CallableSignature(
        (ParameterSpec("seq", values), ParameterSpec("extra", VARIABLE)), result_type
    )
    result = resolve_call(parse_call('f(rows,"a")'), (sig,), read_type)
    elements = make_union((INTEGER, TEXT))
    assert result.return_type == make_generic("dict", TEXT, elements)
    assert result.arguments[0].parameter.type == make_generic("Iterable", elements)
    assert result.signatures[0].parameters[1].type == elements
    assert sig.return_type == result_type


def test_callbacks_provide_inputs_and_outputs_for_generic_results() -> None:
    """Infer callback parameter and result types before reversing them."""
    other = TypeDescriptor("typevar", name="U")
    callback = make_callback(VARIABLE, other)
    signature = make_signature(callback, make_callback(other, VARIABLE))
    result = resolve_call(parse_call("f(run)"), (signature,), read_type)
    assert result.return_type == make_callback(INTEGER, TEXT)
    assert result.arguments[0].parameter.type == make_callback(TEXT, INTEGER)


def test_unconstrained_result_and_union_evidence() -> None:
    """Keep the result unknown when no branch provides type variable evidence."""
    expected = make_union((make_generic("list", VARIABLE), NONE))
    signature = make_signature(expected, VARIABLE)
    result = resolve_call(parse_call("f(rows)"), (signature,), read_type)
    assert result.return_type == INTEGER
    assert result.arguments[0].parameter.type == make_union((make_generic("list", INTEGER), NONE))
    nullable = resolve_call(parse_call("f(None)"), (signature,), read_type)
    assert nullable.return_type == UNKNOWN and not nullable.issues
    union = make_union((make_generic("list", INTEGER), make_generic("list", TEXT)))
    mixed = resolve_call(parse_call("f(mixed)"), (signature,), lambda _: union)
    assert mixed.return_type == make_union((INTEGER, TEXT))
    assert not mixed.issues


def test_static_class_and_instance_types_remain_distinct() -> None:
    """Resolve class references separately from instances of the same name."""
    choices = (
        make_signature(REFERENCE, TEXT),
        make_signature(TypeDescriptor("class", name="TaskReference"), make_named("date")),
    )
    assert resolve_call(parse_call("f(prices)"), choices, read_type).active_signature == 0
    assert resolve_call(parse_call("f(TaskReference)"), choices, read_type).active_signature == 1


def test_generic_mismatch_has_no_inferred_result() -> None:
    """Reject incompatible outer types without fabricating an element type."""
    expected = make_generic("list", VARIABLE)
    result = resolve_call(parse_call("f(1)"), (make_signature(expected, VARIABLE),), read_type)
    (issue,) = result.issues
    assert issue.actual == INTEGER and issue.expected == make_generic("list", UNKNOWN)
    assert result.return_type == UNKNOWN


def test_optional_parameter_does_not_bind_type_parameter_to_none() -> None:
    """Prefer a concrete null branch to a free variable when null is supplied."""
    expected = make_union((VARIABLE, NONE))
    signature = make_signature(expected, VARIABLE)
    absent = resolve_call(parse_call("f(None)"), (signature,), read_type)
    assert absent.return_type == UNKNOWN
    present = resolve_call(parse_call("f(1)"), (signature,), read_type)
    assert present.return_type == INTEGER


def test_concrete_iterable_overload_beats_generic_fallback() -> None:
    """Distinguish the boolean sum overload from the general iterable case."""
    concrete = make_signature(make_generic("Iterable", BOOLEAN), INTEGER)
    general = make_signature(make_generic("Iterable", VARIABLE), make_union((VARIABLE, INTEGER)))
    result = resolve_call(parse_call("f([True, False])"), (general, concrete), read_type)
    assert result.active_signature == 1
    assert result.return_type == INTEGER


def test_closed_signature_beats_unused_variadic_when_arguments_are_known() -> None:
    """Avoid introducing a potential string key when no keywords were supplied."""
    arg = ParameterSpec("mapping", make_generic("Mapping", INTEGER, TEXT))
    extra = ParameterSpec("kwargs", TEXT, kind="var_keyword")
    original = make_generic("dict", INTEGER, TEXT)
    extended = make_generic("dict", make_union((INTEGER, TEXT)), TEXT)
    choices = (CallableSignature((arg, extra), extended), CallableSignature((arg,), original))
    result = resolve_call(parse_call('f({1:"one"})'), choices, read_type)
    assert result.active_signature == 1
    assert result.return_type == original
    uncertain = resolve_call(parse_call('f({1:"one"},**dynamic)'), choices, read_type)
    assert uncertain.matched_indices == (0, 1)

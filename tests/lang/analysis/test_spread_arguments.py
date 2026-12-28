"""Check definite errors and valid alternatives across dynamic argument spreads."""

import pytest

from lclang.lang.analysis.overload_resolution import resolve_call
from lclang.lang.analysis.type_compatibility import UNKNOWN
from lclang.lang.types import CallableSignature, ParameterSpec
from tests.lang.analysis.call_fixtures import (
    BOOLEAN,
    INTEGER,
    TEXT,
    get_text,
    make_signature,
    parse_call,
    read_type,
)


@pytest.mark.parametrize(
    ("source", "kind", "highlight"),
    [
        ("f(value=1, **{'value':2, **kw})", "argument_binding_conflict", "2"),
        ("f(value=1, **{**{'value':2}, dynamic:3})", "argument_binding_conflict", "2"),
        ("f(**{**{'value':'bad'}})", "argument_type_mismatch", "'bad'"),
        ("f(**{'value':0, **{**kw, 'value':'bad'}})", "argument_type_mismatch", "'bad'"),
        ("f(**{'unused':1, **kw})", "unexpected_argument", "1"),
        ("f(**{**{2:1}})", "argument_type_mismatch", "2"),
        ("f(**{**[1]})", "argument_type_mismatch", "[1]"),
        ("f(*rows, 1, value=2)", "argument_binding_conflict", "2"),
        ("f(*rows, 'bad')", "argument_type_mismatch", "'bad'"),
        ("f(*[*rows,'bad'])", "argument_type_mismatch", "'bad'"),
    ],
)
def test_a_dynamic_spread_cannot_erase_a_definite_error(
    source: str,
    kind: str,
    highlight: str,
) -> None:
    """Reject calls that fail for every possible spread and retain the original range."""
    result = resolve_call(parse_call(source), (make_signature(INTEGER),), read_type)
    (issue,) = result.issues
    assert result.return_type == UNKNOWN and not result.matched_indices
    assert issue.kind == kind and get_text(source, issue.node) == highlight


@pytest.mark.parametrize(
    ("source", "actual"),
    [
        ("f(**{'value':'bad', **kw})", UNKNOWN),
        ("f(**{'value':'bad', **{**kw}})", UNKNOWN),
        ("f(**{'value':'bad', dynamic:2})", UNKNOWN),
        ("f(**{**{'value':'bad'}, 'value':2})", INTEGER),
        ("f(**{**kw, **{'value':1}})", INTEGER),
        ("f(*rows,1)", INTEGER),
    ],
)
def test_overrides_inside_one_mapping_do_not_repeat_a_call_keyword(
    source: str,
    actual: object,
) -> None:
    """Distinguish a guaranteed key from an uncertain final value."""
    result = resolve_call(parse_call(source), (make_signature(INTEGER),), read_type)
    assert not result.issues and result.return_type == BOOLEAN
    (argument,) = result.arguments
    assert argument.actual == actual and argument.parameter.name == "value"


def test_occupied_keyword_and_required_positions_constrain_dynamic_lengths() -> None:
    """Keep the last required slot fixed unless another spread could still supply it."""
    signature = CallableSignature((ParameterSpec("x", TEXT), ParameterSpec("y", INTEGER)), BOOLEAN)
    for source in ("f(*rows,'ok',y=2)", "f(*rows,1)", "f(*rows,'ok',*rows)"):
        result = resolve_call(parse_call(source), (signature,), read_type)
        assert not result.issues
    for source, parameter in (("f(*rows,1,y=2)", "x"), ("f(*rows,'bad')", "y")):
        result = resolve_call(parse_call(source), (signature,), read_type)
        (issue,) = result.issues
        assert issue.kind == "argument_type_mismatch" and issue.parameter_name == parameter
    missing = resolve_call(parse_call("f(*rows,x='ok')"), (signature,), read_type)
    (issue,) = missing.issues
    assert issue.kind == "missing_argument" and issue.parameter_name == "y"


def test_ambiguous_positions_preserve_optional_and_variadic_choices() -> None:
    """Do not bind a tail to its earliest slot when another length could make it valid."""
    optional = CallableSignature(
        (ParameterSpec("x", TEXT), ParameterSpec("y", INTEGER, required=False)), BOOLEAN
    )
    variadic = CallableSignature(
        (ParameterSpec("x", TEXT), ParameterSpec("rest", INTEGER, kind="var_positional")), BOOLEAN
    )
    for signature in (optional, variadic):
        for source in ("f(*rows,'ok')", "f(*rows,1)"):
            result = resolve_call(parse_call(source), (signature,), read_type)
            assert result.return_type == BOOLEAN and not result.issues
    assert not resolve_call(parse_call("f(*rows,x='ok',**kw)"), (optional,), read_type).issues

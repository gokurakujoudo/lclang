"""Exercise call syntax, fixed and open spreads, and all parameter kinds."""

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

ALL_KINDS = CallableSignature(
    (
        ParameterSpec("x", INTEGER, kind="positional_only"),
        ParameterSpec("y", TEXT, required=False),
        ParameterSpec("args", INTEGER, kind="var_positional"),
        ParameterSpec("enabled", BOOLEAN, kind="keyword_only"),
        ParameterSpec("kw", TEXT, kind="var_keyword"),
    ),
    BOOLEAN,
)


def test_map_all_argument_kinds_with_source_indices() -> None:
    """Map unpacked values to their original arguments and specialized parameters."""
    source = 'f(*pair, *[3, *(4,5)], enabled=True, x="extra", **{"more":"yes"})'
    call = parse_call(source)
    result = resolve_call(call, (ALL_KINDS,), read_type)
    assert not result.issues
    assert result.return_type == BOOLEAN
    assert [arg.argument_index for arg in result.arguments] == [0, 0, 1, 1, 1, 2, 3, 4]
    assert [arg.parameter_index for arg in result.arguments] == [0, 1, 2, 2, 2, 3, 4, 4]
    assert [arg.actual for arg in result.arguments] == [
        INTEGER,
        TEXT,
        INTEGER,
        INTEGER,
        INTEGER,
        BOOLEAN,
        TEXT,
        TEXT,
    ]
    assert [get_text(source, arg.value) for arg in result.arguments] == [
        "pair",
        "pair",
        "3",
        "4",
        "5",
        "True",
        '"extra"',
        '"yes"',
    ]


@pytest.mark.parametrize(
    ("source", "parameter"),
    [
        ("f(1)", "enabled"),
        ("f(*rows)", "enabled"),
        ("f(**kw)", "x"),
        ("f(enabled=True)", "x"),
        ('f(x="label",enabled=False)', "x"),
    ],
)
def test_missing_argument_accounts_for_each_spread_kind(source: str, parameter: str) -> None:
    """An open spread cannot fill parameters of the opposite kind."""
    call = parse_call(source)
    result = resolve_call(call, (ALL_KINDS,), read_type)
    assert result.return_type == UNKNOWN
    (issue,) = result.issues
    assert issue.kind == "missing_argument"
    assert issue.parameter_name == parameter
    assert issue.node is call


@pytest.mark.parametrize(
    "source",
    [
        "f(*rows,1,enabled=False)",
        "f(1,enabled=True)",
        "f(*rows,**kw)",
        'f(1,y="ok",**{"enabled":0,"enabled":True})',
        'f(1,**{"enabled":0,**kw})',
        "f(1,**{dynamic:False})",
    ],
)
def test_omit_optional_parameters_and_avoid_guessing_dynamic_spreads(source: str) -> None:
    """Report no missing arguments when unknown lengths could supply the rest."""
    result = resolve_call(parse_call(source), (ALL_KINDS,), read_type)
    assert result.return_type == BOOLEAN
    assert not result.issues


@pytest.mark.parametrize(
    ("source", "kind", "text"),
    [
        ("f(1, value=2)", "argument_binding_conflict", "2"),
        ('f(value=1,**{"value":2})', "argument_binding_conflict", "2"),
        ("f(1,2)", "unexpected_argument", "2"),
        ("f(other=3)", "unexpected_argument", "3"),
        ("f(*rows,1,2)", "unexpected_argument", "2"),
        ("f(*True)", "argument_type_mismatch", "True"),
        ("f(*None)", "argument_type_mismatch", "None"),
        ("f(**None)", "argument_type_mismatch", "None"),
        ("f(**[1])", "argument_type_mismatch", "[1]"),
        ("f(**{2:1})", "argument_type_mismatch", "2"),
    ],
)
def test_reject_definite_binding_errors(source: str, kind: str, text: str) -> None:
    """Highlight the specific supplied value that makes a call impossible."""
    result = resolve_call(parse_call(source), (make_signature(INTEGER),), read_type)
    (issue,) = result.issues
    assert issue.kind == kind
    assert get_text(source, issue.node) == text
    assert result.return_type == UNKNOWN
    assert not result.matched_indices


def test_keywords_cannot_fill_positional_only_parameters() -> None:
    """Reject a keyword with no matching keyword slot."""
    signature = CallableSignature((ParameterSpec("x", INTEGER, kind="positional_only"),), TEXT)
    result = resolve_call(parse_call("f(x=1)"), (signature,), read_type)
    (issue,) = result.issues
    assert issue.kind == "unexpected_argument"
    assert issue.parameter_name == "x"

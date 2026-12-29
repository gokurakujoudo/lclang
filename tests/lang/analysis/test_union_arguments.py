"""Regression coverage for union arguments and fixed-length tuples."""

from lclang.lang.analysis.overload_resolution import resolve_call
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_generic, make_named, make_union
from lclang.lang.ast import LclAstNode
from lclang.lang.types import TypeDescriptor
from tests.lang.analysis.call_fixtures import (
    BOOLEAN,
    INTEGER,
    PAIR,
    TEXT,
    make_signature,
    parse_call,
    read_type,
)


def read_choice(node: LclAstNode) -> TypeDescriptor:
    """Both branches can reach the same source position."""
    return make_union((INTEGER, TEXT))


def test_combined_overloads_accept_every_choice() -> None:
    """Different overloads can accept different alternatives of the same argument."""
    shapes = make_signature(INTEGER, INTEGER), make_signature(TEXT, TEXT)
    for expression in ("f(value=choice)", "f(choice)"):
        result = resolve_call(parse_call(expression), shapes, read_choice)
        assert not result.issues
        assert result.matched_indices == (0, 1) and result.active_signature is None
        assert result.return_type == make_union((INTEGER, TEXT))
        assert result.arguments[0].parameter.type == make_union((INTEGER, TEXT))


def test_unsupported_choice_is_not_hidden_by_a_successful_branch() -> None:
    """One valid alternative cannot make the whole call legal."""
    result = resolve_call(
        parse_call("f(choice)"), (make_signature(INTEGER), make_signature(BOOLEAN)), read_choice
    )
    assert result.return_type == UNKNOWN
    assert result.issues[0].kind == "no_matching_overload"


def test_expansion_budget_bounds_calls_with_many_alternatives() -> None:
    """An impossible arity still fails without expanding every possible argument type."""
    call = parse_call("f(" + ", ".join(["choice"] * 20) + ")")
    result = resolve_call(call, (make_signature(INTEGER), make_signature(TEXT)), read_choice)
    assert result.issues[0].kind == "no_matching_overload"


def test_empty_literal_does_not_have_two_elements() -> None:
    """Distinguish an empty tuple from a host tuple whose shape is unknown."""
    call = parse_call("f(())")
    result = resolve_call(call, (make_signature(PAIR),), read_type)
    assert result.issues[0].kind == "argument_type_mismatch"
    variadic = make_generic("tuple", INTEGER, make_named("Ellipsis"))
    assert not resolve_call(call, (make_signature(variadic),), read_type).issues
    assert not resolve_call(call, (make_signature(make_union((PAIR, variadic))),), read_type).issues

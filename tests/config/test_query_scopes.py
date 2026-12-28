"""Resolve local names in recovered declarations and keep later globals visible."""

import pytest

from lclang.config.config_document import ConfigDefinition
from lclang.config.tolerant_parser import (
    get_config_document,
    get_config_fragments,
    parse_config_tolerant,
)
from lclang.lang.analysis.analysis_options import AnalysisOptions
from lclang.lang.analysis.fragment_scopes import infer_fragments, visit_fragments
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_named
from lclang.lang.engine.parser.tolerant_parse_result import get_source_tokens


def resolve_partial(source: str) -> InferenceState:
    """Index a single damaged declaration surrounded by complete definitions."""
    syntax = parse_config_tolerant(source)
    tokens = get_source_tokens(syntax)
    resolver = ScopeResolver(tokens, 0, None, None, None, None)
    definitions = [
        item
        for item in get_config_document(syntax).declarations
        if isinstance(item, ConfigDefinition)
    ]
    (fragment,) = get_config_fragments(syntax)
    globals_by_name = {
        fragment.name: resolver.add_symbol(fragment.name, "incomplete", fragment.span)
    }
    for declaration in definitions:
        globals_by_name[declaration.name] = resolver.add_symbol(
            declaration.name, "definition", declaration.span
        )
    resolver.select_bindings(globals_by_name)
    roots = (*fragment.fragments, *(d.expression for d in definitions))
    iterations = visit_fragments(resolver, syntax, roots)
    state = InferenceState(resolver.freeze(roots), {}, AnalysisOptions())
    infer_fragments(state, roots, iterations)
    return state


@pytest.mark.parametrize("body", ["(name)->name.", "((name)->name."])
def test_local_parameter_and_following_global_keep_separate_identities(body: str) -> None:
    """Extra missing delimiters must never be mistaken for the arrow body."""
    state = resolve_partial(f"name: 5\nx: {body}\ny: name")
    assert not state.diagnostics
    (parameter,) = [s for s in state.symbols if s.kind == "parameter"]
    global_name = state.scope.bindings["name"]
    assert [r.symbol_id for r in state.references.values()] == [
        parameter.symbol_id,
        global_name.symbol_id,
    ]
    assert parameter.span and parameter.span.start.line == 2
    assert not resolve_partial(f"x: {body}").diagnostics


@pytest.mark.parametrize(
    "body", ["[v for v in [1,2]", "(v for v in [1,2]", "{v for v in [1,2]", "{v:v for v in [1,2]"]
)
def test_unfinished_comprehension_binds_its_target_but_does_not_reference_it(body: str) -> None:
    """The loop declaration supplies all head references but is not itself a use."""
    state = resolve_partial(f"x: {body}\ny: x")
    assert not state.diagnostics
    (target,) = [s for s in state.symbols if s.kind == "comprehension"]
    references = [r for r in state.references.values() if r.name == "v"]
    assert len(references) == body.count("v") - 1
    assert all(r.symbol_id == target.symbol_id and r.span != target.span for r in references)
    assert target.type == make_named("int")


def test_incomplete_iterable_does_not_bind_the_source_or_hide_real_errors() -> None:
    """A loop cannot see its own target in its iterable."""
    state = resolve_partial("x: [v for v in v.")
    (issue,) = state.diagnostics
    assert issue.code == "LCL151311" and issue.span and issue.span.start.offset == 15
    (target,) = [s for s in state.symbols if s.kind == "comprehension"]
    assert target.type == UNKNOWN


@pytest.mark.parametrize("body", ["with 1 as local: local.", "try: 1 except 2 as local: local."])
def test_context_and_exception_aliases_preserve_declaration_locations(body: str) -> None:
    """The identifier after as has one use in the unfinished body."""
    state = resolve_partial("x: " + body)
    assert not state.diagnostics
    (reference,) = state.references.values()
    assert reference.name == "local" and reference.symbol_id is not None
    symbol = state.symbols[reference.symbol_id]
    assert symbol.span and symbol.span.start.offset == body.index("local") + 3

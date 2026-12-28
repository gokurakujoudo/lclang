"""Check static arrow inference across forward references and cyclic definitions."""

from datetime import date

import pytest

from lclang.config import ConfigSchema, ConfigSources, analyze_config, parse_config
from lclang.config.analysis.declaration_index import index_config
from lclang.config.expression_adapter import scan_config_tokens
from lclang.lang.analysis.analysis_options import AnalysisOptions
from lclang.lang.analysis.function_inference import prepare_functions
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.type_compatibility import UNKNOWN, make_generic, make_named, make_union
from lclang.lang.ast import LclAstNode
from lclang.lang.stdlib import get_standard_types
from lclang.lang.types import TypeDescriptor, TypeEnvironment

INTEGER = make_named("int")
TEXT = make_named("str")
DATE = make_named("date")


def infer_config(text: str) -> tuple[dict[str, TypeDescriptor], tuple[LclAstNode, ...]]:
    """Solve effective definitions and keep bindings from the same snapshot."""
    document = parse_config(text)
    environment = TypeEnvironment()
    environment.define_variable("business_day", date)
    environment.define_variable("task_id", str)
    environment.define_variable("portfolio", str)
    standard = get_standard_types()
    tokens = scan_config_tokens(text, origin=document.origin)
    index = index_config(
        document, source=tokens, environment=environment.freeze(), standard_types=standard
    )
    definitions = {
        site.symbol.symbol_id: site.expression
        for name, site in index.effective.items()
        if index.scope.bindings[name] is site.symbol
    }
    state = InferenceState(index.scope, standard.declarations, AnalysisOptions())
    limited = prepare_functions(state, index.scope.roots, definitions)
    assert [d.code for d in state.diagnostics] == ["LCL154591"] * len(limited)
    return {
        name: state.symbols[site.symbol.symbol_id].type for name, site in index.effective.items()
    }, limited


def test_forward_business_day_and_command_template() -> None:
    """Resolve calls before declarations and retain typed arguments in formatted strings."""
    values, limits = infer_config(
        "trade_day: previous(calendars.ALL_WEEKDAYS, business_day)\n"
        "tasks.prices.argv: demo(task_id,portfolio,trade_day)\n"
        "previous:(cal,d)->cal.prev_bd(d)\n"
        'demo:(name,book,day)->["python",name,book,f"{day}"]'
    )
    assert not limits
    previous = values["previous"].signatures[0]
    assert [p.type for p in previous.parameters] == [
        TypeDescriptor("instance", name="BDCalendar"),
        DATE,
    ]
    assert previous.return_type == values["trade_day"] == DATE
    demo = values["demo"].signatures[0]
    assert [p.type for p in demo.parameters] == [TEXT, TEXT, DATE]
    assert demo.return_type == values["tasks.prices.argv"] == make_generic("list", TEXT)


def test_polymorphic_projections_specialize_per_call() -> None:
    """Preserve type relationships when several valid inputs give different results."""
    values, limits = infer_config(
        "identity: x->x\n"
        "wrap: x->[x]\n"
        "a: identity(1)\n"
        'b: identity("b")\n'
        "c: wrap(a)\n"
        "d: wrap(b)"
    )
    assert not limits
    for name in ("identity", "wrap"):
        assert values[name].signatures[0].parameters[0].type.kind == "typevar"
    assert (values["a"], values["b"]) == (INTEGER, TEXT)
    assert values["c"] == make_generic("list", INTEGER)
    assert values["d"] == make_generic("list", TEXT)


def test_non_projected_inputs_preserve_union_and_ignore_overridden_function() -> None:
    """Do not treat the first observation as a declared constraint on later callers."""
    values, limits = infer_config("f: x->x\n" "a: f(1)\n" "b: f(x=1.5)\n" "f: x->x+1")
    assert not limits
    combined = make_union((INTEGER, make_named("float")))
    signature = values["f"].signatures[0]
    assert signature.parameters[0].type == signature.return_type == combined


def test_stable_mutual_recursion_does_not_consume_the_budget() -> None:
    """Retain the argument type even when recursive results have no base case."""
    values, limits = infer_config("f:x->g(x)\ng:y->f(y)\nresult:f(1)")
    assert not limits and values["result"] == UNKNOWN
    for name in ("f", "g"):
        signature = values[name].signatures[0]
        assert signature.parameters[0].type == INTEGER
        assert signature.return_type == UNKNOWN


@pytest.mark.parametrize("body", ["f([x])", "[f(x)]"])
def test_recursive_type_growth_is_local(body: str) -> None:
    """Report one source for a growing cycle while retaining independent results."""
    values, limits = infer_config(f"f:x->{body}\nresult:f(1)\nother:y->y+1\nvalid:other(2)")
    assert len(limits) == 1
    assert limits[0].span.start.line == 1
    assert values["valid"] == INTEGER and values["result"] == UNKNOWN


def test_declared_contract_rejects_only_the_incompatible_call() -> None:
    """Keep diagnostics from the final pass and discard intermediate estimates."""
    source = (
        "valid: previous(calendars.ALL_WEEKDAYS, business_day)\n"
        'bad: previous(calendars.ALL_WEEKDAYS, "2026-12-15")\n'
        "previous: (cal,day)->cal.prev_bd(day)"
    )
    env = TypeEnvironment()
    env.define_variable("business_day", date)
    result = analyze_config(source, environment=env.freeze())
    (issue,) = result.diagnostics
    assert issue.span and issue.span.start.line == 2
    assert issue.expected_type == "date" and issue.actual_type == "str"
    fields = {s.name: s.type for s in result.symbols if s.document_id is not None}
    assert fields["valid"] == DATE
    assert fields["bad"] == UNKNOWN


def test_public_analysis_warns_for_growth_without_losing_independent_fields() -> None:
    """Stop a recursive cycle while checking other declarations normally."""
    result = analyze_config("f:x->[f(x)]\nresult:f(1)\nother:y->y+1\nvalid:other(2)")
    (issue,) = result.diagnostics
    assert issue.span and issue.span.start.line == 1
    assert issue.code == "LCL154591" and issue.severity == "warning"
    assert issue.document_id == 0
    fields = {s.name: s.type for s in result.symbols if s.document_id is not None}
    assert fields["valid"] == INTEGER
    assert fields["result"] == UNKNOWN


def test_inference_limit_uses_the_enclosing_declaration_document() -> None:
    """A nested function has its owner's document ID even in a shared inference state."""
    source = "f: x->[f(x)]\nanswer: f(1)"
    document = parse_config(source)
    index = index_config(
        document,
        document_id=7,
        source=scan_config_tokens(source, origin=document.origin),
    )
    state = InferenceState(index.scope, {}, AnalysisOptions())
    state.document_id = 0
    definitions = {s.symbol.symbol_id: s.expression for s in index.declarations}
    prepare_functions(
        state,
        index.scope.roots,
        definitions,
        root_documents={id(n): 7 for n in index.scope.roots},
    )
    (issue,) = state.diagnostics
    assert issue.code == "LCL154591" and issue.document_id == 7
    assert state.document_id == 0


def test_an_unrelated_large_tuple_never_consumes_an_arrows_budget() -> None:
    """An ordinary declaration needs no extra work when a function is present."""
    items = ",".join(["1"] * 300)
    result = analyze_config(f"a:({items})\nb:a[0]\nf:x->x+1\nanswer:f(1)")
    assert not result.diagnostics
    fields = {s.name: s.type for s in result.symbols if s.document_id is not None}
    assert len(fields["a"].args) == 300
    assert fields["b"] == fields["answer"] == INTEGER


def test_scoped_environment_lookup_propagates_across_forward_calls() -> None:
    """Follow a constant environment name without reading the process environment."""
    result = analyze_config(
        "answer: total(2)\n"
        'total: x -> env.get("COUNT") + x\n'
        "env.COUNT: 40\n"
        'other: env.get(name="BUMP")(1)\n'
        "env.BUMP: x -> x+1"
    )
    assert not result.diagnostics
    fields = {s.qualified_name: s.type for s in result.symbols if s.document_id is not None}
    assert fields["answer"] == fields["other"] == INTEGER
    assert fields["env.BUMP"].signatures[0].parameters[0].type == INTEGER


def test_invalid_calendar_does_not_change_the_other_callers_result() -> None:
    """Preserve the inferred contract across a good and a bad receiver."""
    host = TypeEnvironment()
    host.define_variable("day", date)
    result = analyze_config(
        "previous: (cal,d)->cal.prev_bd(d)\n"
        "invalid: previous(1,day)\n"
        "valid: previous(calendars.ALL_WEEKDAYS,day)",
        environment=host.freeze(),
    )
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191" and issue.span and issue.span.start.line == 2
    fields = {s.name: s.type for s in result.symbols if s.document_id is not None}
    assert fields["valid"] == DATE and fields["invalid"] == UNKNOWN


def test_unresolved_safe_access_has_the_same_type_inside_an_arrow() -> None:
    """Do not infer a concrete null or a field error before the import resolves."""
    schema = ConfigSchema()
    schema.define_field("answer", int)
    result = analyze_config(
        'import? "unknown.lclcfg" as rates\n'
        "f: x -> rates?.missing\nanswer: f(1)\ndirect: rates?.missing",
        source_path="root.lclcfg",
        schema=schema,
    )
    assert [d.code for d in result.diagnostics] == ["LCL342381"]
    fields = {s.name: s.type for s in result.symbols if s.document_id is not None}
    assert fields["f"].signatures[0].return_type == UNKNOWN
    assert fields["answer"] == fields["direct"] == UNKNOWN


@pytest.mark.parametrize("ambiguous", [False, True])
@pytest.mark.parametrize("forward", [False, True])
def test_calendar_arguments_reach_their_own_call_sites(ambiguous: bool, forward: bool) -> None:
    """Reject a known bad receiver without invalidating a valid call through a wrapper."""

    class Another:
        def prev_bd(self, day: date) -> date:
            raise AssertionError("Analysis must not query a host calendar.")

    env = TypeEnvironment()
    env.define_variable("day", date)
    if ambiguous:
        env.define_class(Another)
    wrapper = "outer: (cal,day)->previous(d=day,c=cal)\n" if forward else ""
    target = "outer" if forward else "previous"
    source = (
        "previous: (c,d)->c.prev_bd(d)\n"
        f"{wrapper}good: {target}(calendars.ALL_WEEKDAYS,day)\nbad: {target}(1,day)"
    )
    result = analyze_config(source, environment=env.freeze())
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191" and issue.span
    assert issue.span.start.offset == source.rindex("1")
    assert issue.expected_type == "BDCalendar" and issue.actual_type == "int"
    fields = {s.name: s.type for s in result.symbols if s.document_id is not None}
    assert fields["good"] == DATE and fields["bad"] == UNKNOWN
    assert fields[target].signatures[0].parameters[0].type.name == "BDCalendar"


@pytest.mark.parametrize("forward", [False, True])
def test_nested_forwarders_do_not_exhaust_the_recursive_budget(forward: bool) -> None:
    """Acyclic forwarding functions need the same evidence in either source order."""
    depth = 20
    declarations = [f"f{i}: x->[f{i+1}(x)]" for i in range(depth)]
    declarations.append(f"f{depth}: x->x")
    if not forward:
        declarations.reverse()
    result = analyze_config("\n".join([*declarations, "answer: f0(1)"]))
    assert not result.diagnostics
    answer = next(s.type for s in result.symbols if s.name == "answer")
    for _ in range(depth):
        assert answer.name == "list"
        answer = answer.args[0]
    assert answer == INTEGER


def test_long_forward_chain_and_many_calls_share_one_signature() -> None:
    """A long acyclic chain should not hit a fixed document-wide iteration limit."""
    depth = 200
    values, limits = infer_config(
        "\n".join(
            [
                "result:f(a0)",
                *(f"a{i}:a{i+1}" for i in range(depth)),
                f"a{depth}:1",
                "f:x->x+1",
                *(f"value{i}:f({i})" for i in range(300)),
            ]
        )
    )
    assert not limits
    assert values["result"] == values["value299"] == INTEGER
    assert values["f"].signatures[0].parameters[0].type == INTEGER


def test_alias_calls_share_the_declaring_function_and_stop_at_cycles() -> None:
    """Resolve aliases from lexical bindings even when they precede the function."""
    values, limits = infer_config(
        "result:forward(1)\nforward:another\nanother:increment\nincrement:x->x+1\n" "a:b\nb:a"
    )
    assert not limits
    assert values["forward"] == values["increment"]
    assert values["result"] == INTEGER
    assert values["a"] == values["b"] == UNKNOWN


def test_nested_calls_forward_only_declared_requirements() -> None:
    """Propagate a declared date type without treating an invalid string as evidence."""
    values, limits = infer_config(
        "previous: x->inner(x)\ninner: d->calendars.ALL_WEEKDAYS.prev_bd(d)\n"
        'bad: previous("not a day")'
    )
    assert not limits
    for name in ("inner", "previous"):
        signature = values[name].signatures[0]
        assert signature.parameters[0].type == signature.return_type == DATE
    assert values["bad"] == UNKNOWN


def test_recursive_limits_and_arrow_types_belong_to_each_import_occurrence() -> None:
    """Locate recursive inference warnings at the two actual function declarations."""
    sources = ConfigSources()
    sources.define_source("part.lclcfg", "f: x -> [f(x)]\nresult: f(1)")
    text = 'import "part.lclcfg" as one\nimport "part.lclcfg" as two'
    result = analyze_config(text, sources=sources, source_path="root.lclcfg")
    assert [(item.document_id, item.code) for item in result.diagnostics] == [
        (1, "LCL154591"),
        (2, "LCL154591"),
    ]
    for issue in result.diagnostics:
        assert issue.span and issue.span.start.line == 1
        assert issue.span.origin == result.documents[issue.document_id or 0].syntax.origin
    assert {entry.document_id for entry in result.expression_types} == {1, 2}

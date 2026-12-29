"""Check host methods through Python type aliases."""

from lclang.lang import parse_expression_tolerant
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeEnvironment

type Count = int
type NumberList = list[Count]
type Tree = int | list[Tree]


class Result:
    """An alias in a return annotation still exposes this field."""

    count: Count


type Response = Result


class Events:
    """An event source with aliased inputs and a named result."""

    def load(self, count: Count, ids: NumberList) -> Response:
        raise AssertionError


def test_aliases_check_arguments_and_preserve_member_completions() -> None:
    """Locate each bad argument and suggest the field after an incomplete access."""
    host = TypeEnvironment()
    host.define_class(Events)
    host.define_class(Result)
    host.define_variable("events", Events)
    snapshot = host.freeze()
    assert not snapshot.diagnostics
    good = analyze_expression("events.load(1, [2]).count", environment=snapshot)
    assert not good.diagnostics and good.expression_types[0].type.name == "int"
    source = 'events.load("bad", [2, "wrong"])'
    bad = analyze_expression(source, environment=snapshot)
    assert [d.code for d in bad.diagnostics] == ["LCL152191", "LCL152191"]
    assert [source[d.span.start.offset : d.span.end.offset] for d in bad.diagnostics if d.span] == [
        '"bad"',
        '"wrong"',
    ]
    draft = parse_expression_tolerant("events.load(1, [2]).")
    result = analyze_expression(draft, environment=snapshot)
    assert {item.label for item in result.get_completions_at(draft.document.span.end)} == {"count"}


def test_recursive_alias_keeps_its_name_in_argument_diagnostics() -> None:
    """Keep the boundary legible without treating the recursive part as a class."""

    def visit(tree: Tree) -> bool:
        raise AssertionError

    host = TypeEnvironment()
    host.define_function("visit", visit)
    snapshot = host.freeze()
    failure = analyze_expression('visit("bad")', environment=snapshot)
    (issue,) = (d for d in failure.diagnostics if d.code == "LCL152191")
    assert issue.expected_type == "int | list[Tree]"
    success = analyze_expression("visit([1, [2]])", environment=snapshot)
    assert not any(d.severity == "error" for d in success.diagnostics)

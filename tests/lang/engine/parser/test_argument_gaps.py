"""Keep empty call arguments out of the executable expression fragments."""

import pytest

from lclang.error import LclSyntaxError
from lclang.lang import parse_expression, parse_expression_tolerant, to_source
from lclang.lang.analysis import analyze_expression
from lclang.lang.engine.parser.tolerant_parse_result import get_expression_fragments
from lclang.lang.types import TypeEnvironment


@pytest.mark.parametrize(
    ("text", "fragments", "count"),
    [
        ("foo(,x)", ["foo", "x"], 1),
        ("outer(foo(x,,,y), z)", ["outer", "foo", "x", "y", "z"], 2),
        ("service.send(Ready.OK,,retry=n)", ["service.send", "Ready.OK", "n"], 1),
        ("factory()(x,,y)", ["factory()", "x", "y"], 1),
    ],
)
def test_call_gaps_have_empty_ranges(text: str, fragments: list[str], count: int) -> None:
    """Preserve the strict failure while retaining maximal intact subexpressions."""
    with pytest.raises(LclSyntaxError) as exc:
        parse_expression(text)
    draft = parse_expression_tolerant(text)
    assert draft.document.kind == "error_expression"
    assert draft.diagnostics[0].code == exc.value.code
    assert draft.diagnostics[0].span == exc.value.span
    gaps = [n for n in draft.incomplete_nodes if n.kind == "missing_expression"]
    assert len(gaps) == count
    for gap in gaps:
        assert gap.span.start == gap.span.end
        assert text[gap.span.start.offset] == ","
    assert [to_source(x) for x in get_expression_fragments(draft)] == fragments


@pytest.mark.parametrize("prefix", ["key=1", "**params"])
@pytest.mark.parametrize("access", [".", "?."])
def test_failed_repairs_do_not_invent_bindings(prefix: str, access: str) -> None:
    """Neither keyword labels nor dangling member names can be free references."""
    text = f"func({prefix},, x=receiver{access}READY, y=missing_value)"
    env = TypeEnvironment()
    for name in ("func", "params", "receiver", "READY", "x", "key"):
        env.define_variable(name, int)
    result = analyze_expression(text, environment=env.freeze())
    source = result.documents[0].syntax.source
    assert result.find_definition_at(source.get_position_at(text.index("READY"))) is None
    assert result.find_definition_at(source.get_position_at(text.index("x="))) is None
    unknown = [
        text[d.span.start.offset : d.span.end.offset]
        for d in result.diagnostics
        if d.code == "LCL151311" and d.span
    ]
    assert unknown == ["missing_value"]
    assert not any(
        n.kind == "missing_expression" for n in result.documents[0].syntax.incomplete_nodes
    )


def test_trailing_comma_is_not_a_missing_argument() -> None:
    """Leave an already valid call alone."""
    result = parse_expression_tolerant("foo(x,)")
    assert not result.diagnostics and not result.incomplete_nodes

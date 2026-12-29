"""Compare iteration types and argument diagnostics with real Frame evaluation."""

from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator, Generator, Iterator

import pytest

from lclang.error import LanguageErrorCode, LclEvaluationError
from lclang.lang import SourcePosition, define_frame
from lclang.lang.analysis import analyze_expression
from lclang.lang.analysis.inference_state import describe_type
from lclang.lang.analysis.type_compatibility import make_generic, make_named
from lclang.lang.analysis.type_matching import accepts_type
from lclang.lang.types import TypeDescriptor, TypeEnvironment


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", ["[1, 2]", "(item for item in [1, 2])"])
@pytest.mark.parametrize(
    ("source", "expected", "result"),
    [
        ("iter.collect(rows)", "list[int]", [1, 2]),
        ("sum(iter.collect(rows))", "int", 3),
        ("[*rows]", "list[int]", [1, 2]),
        ("pow(*rows)", "Unknown", 1),
        ("[x for x in rows]", "list[int]", [1, 2]),
        ("sum(rows)", "int", 3),
    ],
)
async def test_iteration_consumers_agree_with_runtime(
    rows: str, source: str, expected: str, result: object
) -> None:
    """An LCL generator reaches a synchronous consumer only after collection."""
    text = source.replace("rows", rows)
    analysis = analyze_expression(text)
    inferred = describe_type(analysis.expression_types[0].type)
    async with define_frame() as frame:
        if source == "sum(rows)" and rows.startswith("("):
            (issue,) = analysis.diagnostics
            assert inferred == "Unknown"
            assert issue.code == LanguageErrorCode.E52_NO_MATCHING_OVERLOAD
            assert issue.actual_type == "AsyncIterator[int]" and "iter.collect" in issue.message
            assert issue.span and text[issue.span.start.offset : issue.span.end.offset] == rows
            with pytest.raises(LclEvaluationError) as caught:
                await frame.evaluate(text)
            assert caught.value.code == "LCL132811"
        else:
            assert not analysis.diagnostics and inferred == expected
            assert await frame.evaluate(text) == result


@pytest.mark.parametrize(
    "annotation",
    [
        Iterator[int],
        Generator[int, str, bool],
        AsyncIterable[int],
        AsyncIterator[int],
        AsyncGenerator[int, str],
    ],
)
def test_host_protocols_preserve_the_yielded_item(annotation: object) -> None:
    """The first type argument describes the item, independently of the send type."""
    env = TypeEnvironment()
    env.define_variable("rows", annotation)
    for source in ("[x for x in rows]", "[*rows]", "iter.collect(rows)"):
        analysis = analyze_expression(source, environment=env.freeze())
        assert not analysis.diagnostics
        assert describe_type(analysis.expression_types[0].type) == "list[int]"


def test_async_comprehension_members_and_unknown_input() -> None:
    """Member suggestions use the declared element, while unknown inputs stay open."""

    class Row:
        amount: int

    env = TypeEnvironment()
    env.define_class(Row)
    env.define_variable("rows", AsyncIterator[Row])
    env.define_variable("opaque", TypeDescriptor("unknown"))
    snapshot = env.freeze()
    source = "[row.am for row in rows]"
    analysis = analyze_expression(source, environment=snapshot)
    offset = source.index(" for")
    point = SourcePosition(1, offset + 1, offset)
    assert "amount" in {item.label for item in analysis.get_completions_at(point)}
    assert not analyze_expression("sum(opaque)", environment=snapshot).diagnostics


@pytest.mark.parametrize("prefix", ["", "Async"])
def test_generator_implements_only_its_own_iterator_protocol(prefix: str) -> None:
    """Matching a generator to an iterator projects the yield type alone."""
    integer = make_named("int")
    generator = make_generic(prefix + "Generator", integer, make_named("str"))
    assert accepts_type(generator, make_generic(prefix + "Iterator", integer))
    other = "Iterator" if prefix else "AsyncIterator"
    assert not accepts_type(generator, make_generic(other, integer))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "filter(x -> x, [1])",
        "sorted([1], key=x -> x)",
        "min([1], key=x -> x)",
        "max(1, 2, key=x -> x)",
    ],
)
async def test_synchronous_callbacks_reject_direct_arrows(text: str) -> None:
    """The builtins require a synchronous callback even for a single input."""
    (issue,) = analyze_expression(text).diagnostics
    assert "synchronous" in issue.message and "comprehension" in issue.message
    assert issue.span and text[issue.span.start.offset : issue.span.end.offset] == "x -> x"
    async with define_frame() as frame:
        with pytest.raises(LclEvaluationError) as caught:
            await frame.evaluate(text)
        assert caught.value.code == "LCL132197"


def test_callback_constraint_belongs_to_the_standard_signature() -> None:
    """An unrelated host declaration and unknown callbacks remain usable."""

    def select(function: object, values: list[int]) -> int:
        raise AssertionError("the analyzer must not execute callbacks")

    env = TypeEnvironment()
    env.define_function("filter", select)
    env.define_variable("callback", TypeDescriptor("unknown"))
    snapshot = env.freeze()
    assert not analyze_expression("filter(x -> x, [1])", environment=snapshot).diagnostics
    assert not analyze_expression("sorted([1], key=callback)", environment=snapshot).diagnostics
    assert not analyze_expression("iter.collect(map(x -> x, [1]))").diagnostics

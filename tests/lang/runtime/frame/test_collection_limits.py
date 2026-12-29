"""Bound materialized results without over-reading host iterators."""

from collections.abc import AsyncGenerator, AsyncIterator, Iterator, Mapping

import pytest

from lclang.error import LclErrorGroup, LclEvaluationError, RuntimeErrorCode
from lclang.lang import EvaluationLimits, Frame, define_module

pytestmark = pytest.mark.asyncio
LIMIT = RuntimeErrorCode.E37_COLLECTION_ITEM_LIMIT_EXCEEDED


def limited(source: str, **values: object) -> Frame:
    """Use the same budget for every syntax family."""
    return Frame(
        define_module("limit", {"result": source}),
        values=values,
        limits=EvaluationLimits(max_collection_items=2),
    )


@pytest.mark.parametrize(
    "source",
    [
        "[*values]",
        "(*values,)",
        "{*values}",
        "[x for x in values]",
        "{x for x in values}",
        "{x: x for x in values}",
        "[*values for flag in [1]]",
        "[x for flag in [1] for x in values]",
        "[*(x for x in values)]",
    ],
)
@pytest.mark.parametrize("asynchronous", [False, True])
async def test_limit_stops_before_a_later_error(source: str, asynchronous: bool) -> None:
    """Only three items are requested and fresh host generators close before returning."""
    seen: list[int] = []
    closed: list[str] = []

    class SyncValues:
        def __iter__(self) -> Iterator[int]:
            try:
                for number in range(3):
                    seen.append(number)
                    yield number
                raise AssertionError("advanced past the limit")
            finally:
                closed.append("sync")

    class AsyncValues:
        async def __aiter__(self) -> AsyncIterator[int]:
            try:
                for number in range(3):
                    seen.append(number)
                    yield number
                raise AssertionError("advanced past the limit")
            finally:
                closed.append("async")

    async with limited(source, values=AsyncValues() if asynchronous else SyncValues()) as frame:
        with pytest.raises(LclEvaluationError) as caught:
            await frame.get("result")
        assert caught.value.code == LIMIT
        assert caught.value.span is not None
        assert seen == [0, 1, 2]
        assert closed == ["async" if asynchronous else "sync"]


async def test_supplied_iterator_stays_with_its_caller() -> None:
    """The consumer may resume a borrowed iterator after an oversized expansion."""
    data = (x for x in range(5))
    try:
        async with limited("[*items]", items=data) as frame:
            with pytest.raises(LclEvaluationError) as caught:
                await frame.get("result")
            span = caught.value.span
            assert caught.value.code == LIMIT and span is not None
            assert (span.start.offset, span.end.offset) == (1, 7)
        assert next(data) == 3
    finally:
        data.close()


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("{*values}", {1, 2}),
        ("{n for n in values}", {1, 2}),
        ("{1: 2, 1: 3, 2: 4}", {1: 3, 2: 4}),
        ("{n: n for n in values}", {1: 1, 2: 2}),
    ],
)
async def test_limit_counts_unique_entries(source: str, expected: object) -> None:
    """Replacing keys and revisiting set elements leave the result at the limit."""
    async with limited(source, values=(1, 1, 2, 1)) as frame:
        assert await frame.get("result") == expected


@pytest.mark.parametrize("source", ["{**data}", "{**data for x in [0]}"])
async def test_mapping_expansion_stops_on_the_first_distinct_excess_key(source: str) -> None:
    """Mapping expansion reads one key and value at a time."""
    reads: list[int] = []

    class Values(Mapping[int, int]):
        def __len__(self) -> int:
            return 5

        def __getitem__(self, key: int) -> int:
            reads.append(key)
            return key

        def __iter__(self) -> Iterator[int]:
            return iter(range(5))

    async with limited(source, data=Values()) as frame:
        with pytest.raises(LclEvaluationError) as caught:
            await frame.get("result")
        assert caught.value.code == LIMIT and reads == [0, 1, 2]


@pytest.mark.parametrize(
    "source",
    [
        "[0, 1, 2, later()]",
        "{0, 1, 2, later()}",
        "{a=0,b=1,c=2,d=later()}",
        "{0:1,1:2,2:3,3:later()}",
    ],
)
async def test_oversized_display_does_not_call_later_expressions(source: str) -> None:
    """The first oversized entry takes precedence over subsequent expressions."""
    calls = 0

    def later() -> None:
        nonlocal calls
        calls += 1

    async with limited(source, later=later) as frame:
        with pytest.raises(LclEvaluationError) as caught:
            await frame.get("result")
        assert caught.value.code == LIMIT and calls == 0


async def test_close_failure_does_not_replace_the_limit() -> None:
    """An owned generator can fail during early close."""
    failure = ValueError("close failed")

    class Values:
        async def __aiter__(self) -> AsyncIterator[int]:
            try:
                for item in range(4):
                    yield item
            finally:
                raise failure

    async with limited("[*values]", values=Values()) as frame:
        with pytest.raises(LclErrorGroup) as caught:
            await frame.get("result")
        limit, cleanup = caught.value.exceptions
        assert isinstance(limit, LclEvaluationError) and limit.code == LIMIT
        assert cleanup.__cause__ is failure


async def test_async_iterator_can_resume_after_a_filtered_comprehension() -> None:
    """Only accepted values count, and the caller can resume its own generator."""

    async def values() -> AsyncGenerator[int]:
        for item in range(6):
            yield item

    stream = values()
    try:
        async with limited("[n for n in items if n > 0]", items=stream) as frame:
            with pytest.raises(LclEvaluationError) as caught:
                await frame.get("result")
            assert caught.value.code == LIMIT
        assert await anext(stream) == 4
    finally:
        await stream.aclose()


@pytest.mark.parametrize("source", ["{**data}", "{**data for x in [1]}"])
async def test_mapping_key_generator_closes_before_limit_is_reported(source: str) -> None:
    """Bindings retained by the diagnostic traceback must not delay cleanup."""
    closed: list[bool] = []

    class Values(Mapping[int, int]):
        def __len__(self) -> int:
            return 5

        def __getitem__(self, key: int) -> int:
            return key

        def __iter__(self) -> Iterator[int]:
            try:
                yield from range(5)
            finally:
                closed.append(True)
                raise ValueError("key cleanup")

    async with limited(source, data=Values()) as frame:
        with pytest.raises(LclErrorGroup) as caught:
            await frame.get("result")
        limit, cleanup = caught.value.exceptions
        assert isinstance(limit, LclEvaluationError) and limit.code == LIMIT
        assert isinstance(cleanup.__cause__, ValueError)
        assert str(cleanup.__cause__) == "key cleanup"
        assert closed == [True]

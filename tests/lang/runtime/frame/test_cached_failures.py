"""Replaying a cached failure keeps the evaluation path and releases earlier readers."""

import asyncio
import gc
import traceback
import weakref

import pytest

from lclang.error import LclEvaluationError
from lclang.lang import Frame, define_frame, define_module


async def read_failure(frame: Frame, name: str) -> LclEvaluationError:
    """Catch the actual exception without keeping a separate traceback alive."""
    try:
        await frame.get(name)
    except LclEvaluationError as error:
        return error
    raise AssertionError("expected a cached failure")


def traceback_depth(error: LclEvaluationError) -> int:
    """Count links without retaining the underlying frames."""
    return sum(1 for _ in traceback.walk_tb(error.__traceback__))


@pytest.mark.asyncio
async def test_failure_replay_has_a_bounded_traceback_per_binding() -> None:
    """A shared error retains each publication site across a thousand reads."""
    module = define_module("arithmetic", {"bad": "1 / 0", "outer": "bad + 1"})
    async with define_frame(module) as frame:
        first = await read_failure(frame, "outer")
        cause = first.__cause__
        assert isinstance(cause, ZeroDivisionError)
        assert first.variable_stack == ("outer", "bad")
        assert first.span == module.definitions["bad"].span
        scene = str(first)
        depths: dict[str, int] = {}
        for i in range(1, 1001):
            for name in ("bad", "outer"):
                error = await read_failure(frame, name)
                assert error is first
                if i == 10:
                    depths[name] = traceback_depth(error)
                if i == 1000:
                    assert traceback_depth(error) == depths[name]
        assert depths["outer"] > depths["bad"]
        readers = await asyncio.gather(*(read_failure(frame, "bad") for _ in range(10)))
        assert all(error is first for error in readers)
        assert first.__cause__ is cause
        assert str(first) == scene


@pytest.mark.asyncio
async def test_next_read_releases_the_previous_readers_locals() -> None:
    """A handler local survives only until the next reader replaces its traceback."""

    class Request:
        pass

    async def read_request(frame: Frame) -> weakref.ReferenceType[Request]:
        request = Request()
        try:
            await frame.get("bad")
        except LclEvaluationError:
            return weakref.ref(request)
        raise AssertionError("expected a cached failure")

    async with define_frame(define_module("app", {"bad": "1 / 0"})) as frame:
        first = await read_failure(frame, "bad")
        previous = await read_request(frame)
        assert await read_failure(frame, "bad") is first
        gc.collect()
        assert previous() is None


@pytest.mark.asyncio
async def test_refresh_and_a_masked_reader_do_not_change_the_original_scene() -> None:
    """Masks detach diagnostics and recalculation replaces only the live entry."""
    denominator = 0
    module = define_module("app", {"bad": "42 / divisor()"})
    async with (
        Frame(module, values={"divisor": lambda: denominator}) as frame,
        frame.derive(define_module("child", {}), masked_names={"bad"}) as child,
    ):
        first = await read_failure(frame, "bad")
        scene = str(first)
        assert "42 / divisor()" in scene
        hidden = await read_failure(child, "bad")
        assert hidden is not first
        assert "42 / divisor()" not in str(hidden)
        assert await read_failure(frame, "bad") is first
        assert str(first) == scene
        with pytest.raises(LclEvaluationError) as refreshed:
            await frame.recalculate("bad")
        assert refreshed.value is not first
        assert await read_failure(frame, "bad") is refreshed.value
        denominator = 2
        assert await frame.recalculate("bad") == 21
        assert await frame.get("bad") == 21

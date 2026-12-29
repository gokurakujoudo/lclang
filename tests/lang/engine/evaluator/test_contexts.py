"""Unit tests mirroring :mod:`lclang.lang.engine.evaluator.context_manager_evaluation`."""

import asyncio

import pytest

from lclang.error import LclErrorGroup, LclEvaluationError
from lclang.lang.engine.evaluator.ast_interpreter import interpret_expression
from lclang.lang.engine.parser import parse_expression
from tests.lang.engine.evaluator.context_support import AsyncManager, SyncManager


@pytest.mark.asyncio
async def test_sync_manager_binds_body_value_without_mutating_caller() -> None:
    """A sync enter result is local to the with body."""
    events: list[str] = []
    values: dict[str, object] = {
        "resource": SyncManager("resource", events, value=42),
        "item": "outer",
    }
    source = "with resource as item: item"
    assert await interpret_expression(parse_expression(source), values) == 42
    assert values["item"] == "outer"
    assert events == ["enter resource", "exit resource"]


@pytest.mark.asyncio
async def test_async_protocol_is_preferred_and_awaited() -> None:
    """A complete async protocol takes precedence over sync methods."""
    events: list[str] = []
    manager = AsyncManager(events, "ready")
    node = parse_expression("with manager as value: value")
    assert await interpret_expression(node, {"manager": manager}) == "ready"
    assert events == ["async enter", "async exit"]


@pytest.mark.asyncio
async def test_later_context_resolves_earlier_binding() -> None:
    """Context items acquire left-to-right through progressively nested scope."""
    events: list[str] = []
    first = SyncManager("first", events, value=3)

    def make(value: object) -> SyncManager:
        return SyncManager("second", events, value=int(str(value)) + 1)

    source = "with first as value, make(value) as next_value: next_value"
    assert await interpret_expression(parse_expression(source), {"first": first, "make": make}) == 4
    assert events == ["enter first", "enter second", "exit second", "exit first"]


@pytest.mark.asyncio
async def test_later_entry_failure_unwinds_earlier_manager() -> None:
    """An acquired manager exits when the next manager cannot enter."""
    events: list[str] = []
    first = SyncManager("first", events)
    second = SyncManager("second", events, enter_error=ValueError("no entry"))
    with pytest.raises(LclEvaluationError) as caught:
        await interpret_expression(parse_expression("with first, second: None"), locals())
    assert isinstance(caught.value.__cause__, ValueError)
    assert first.seen_error is caught.value
    assert caught.value.code == "LCL138811"
    assert caught.value.__cause__ is second.enter_error
    assert events == ["enter first", "enter second", "exit first"]


@pytest.mark.asyncio
async def test_truthy_exit_suppresses_body_failure() -> None:
    """A suppressing exit converts the failed with expression to ``None``."""
    events: list[str] = []
    manager = SyncManager("manager", events, suppress=True)

    def fail() -> None:
        raise ValueError("suppressed")

    source = "with manager: fail()"
    assert (
        await interpret_expression(parse_expression(source), {"manager": manager, "fail": fail})
        is None
    )
    assert isinstance(manager.seen_error, LclEvaluationError)


@pytest.mark.asyncio
async def test_falsey_exit_preserves_wrapped_body_failure() -> None:
    """A non-suppressing manager receives and propagates the body failure."""
    events: list[str] = []
    manager = SyncManager("manager", events)

    def fail() -> None:
        raise ValueError("visible")

    with pytest.raises(LclEvaluationError) as caught:
        await interpret_expression(
            parse_expression("with manager: fail()"), {"manager": manager, "fail": fail}
        )
    assert manager.seen_error is caught.value
    assert isinstance(caught.value.__cause__, ValueError)


@pytest.mark.asyncio
async def test_exit_failure_replaces_successful_body_result() -> None:
    """A cleanup error becomes the source-aware with-node failure."""
    events: list[str] = []
    manager = SyncManager("manager", events, exit_error=RuntimeError("cleanup"))
    with pytest.raises(LclEvaluationError) as caught:
        await interpret_expression(parse_expression("with manager: 42"), {"manager": manager})
    assert isinstance(caught.value.__cause__, RuntimeError)


@pytest.mark.asyncio
async def test_sync_protocol_results_are_auto_awaited() -> None:
    """Awaitables returned from nominal sync methods are fully resolved."""
    events: list[str] = []

    class AwaitingManager:
        def __enter__(self) -> object:
            async def entered() -> str:
                events.append("entered")
                return "value"

            return entered()

        def __exit__(self, *details: object) -> object:
            del details

            async def exited() -> bool:
                events.append("exited")
                return False

            return exited()

    manager = AwaitingManager()
    source = "with manager as value: value"
    assert (
        await interpret_expression(parse_expression(source), {"manager": manager, **locals()})
        == "value"
    )
    assert events == ["entered", "exited"]


@pytest.mark.asyncio
async def test_cancellation_unwinds_and_is_not_wrapped() -> None:
    """Cancellation reaches exits and then remains a direct base exception."""
    events: list[str] = []
    manager = SyncManager("manager", events)

    async def cancel() -> None:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await interpret_expression(
            parse_expression("with manager: cancel()"), {"manager": manager, "cancel": cancel}
        )
    assert isinstance(manager.seen_error, asyncio.CancelledError)
    assert events == ["enter manager", "exit manager"]


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_exit", [False, True])
async def test_incomplete_protocol_never_starts_acquisition(invalid_exit: bool) -> None:
    """A later manager with no usable exit cannot acquire a resource."""
    events: list[str] = []

    class Partial:
        def __enter__(self) -> None:
            events.append("leaked")

    class Invalid(Partial):
        __exit__ = None

    first = SyncManager("first", events)
    partial = Invalid() if invalid_exit else Partial()
    with pytest.raises(LclEvaluationError) as caught:
        await interpret_expression(
            parse_expression("with first, partial: 1"), {"first": first, "partial": partial}
        )
    assert caught.value.code == "LCL138811"
    assert first.seen_error is caught.value
    assert events == ["enter first", "exit first"]


@pytest.mark.asyncio
async def test_suppression_truth_failure_preserves_execution_error() -> None:
    """A failing truth test is part of cleanup, and only failures require that test."""
    events: list[str] = []
    original = ValueError("body")
    cleanup = RuntimeError("truth")

    def fail() -> None:
        raise original

    class Manager:
        def __enter__(self) -> None:
            events.append("enter")

        def __exit__(self, *details: object) -> object:
            events.append("exit")
            return self

        def __bool__(self) -> bool:
            events.append("truth")
            raise cleanup

    values = {"manager": Manager(), "fail": fail}
    assert await interpret_expression(parse_expression("with manager: 42"), values) == 42
    assert events == ["enter", "exit"]
    with pytest.raises(LclErrorGroup) as caught:
        await interpret_expression(parse_expression("with manager: fail()"), values)
    assert events == ["enter", "exit", "enter", "exit", "truth"]
    assert caught.value.code == "LCL138911"
    body, exit_error = caught.value.exceptions
    assert body.__cause__ is original
    assert isinstance(exit_error, LclEvaluationError)
    assert exit_error.code == "LCL138812"
    assert exit_error.__cause__ is cleanup

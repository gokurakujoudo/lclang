"""Unit tests mirroring :mod:`lclang.lang.engine.evaluator.logical_evaluation`."""

import pytest

from lclang.error import LclEvaluationError
from lclang.lang.common.identifiers import VarName
from lclang.lang.engine.evaluator.ast_interpreter import interpret_expression
from lclang.lang.engine.parser import parse_expression
from tests.lang.engine.evaluator.recording_resolver import RecordingResolver


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, True), (1, False), (None, True), ("value", False)],
)
async def test_logical_not_returns_boolean(value: object, expected: bool) -> None:
    """Logical negation uses the resolved operand's ordinary truth value."""
    assert await interpret_expression(parse_expression("not value"), {"value": value}) is expected


@pytest.mark.asyncio
async def test_boolean_operations_preserve_operand_values() -> None:
    """And/or return selected operands instead of coercing them to booleans."""
    values = {"truthy": "yes", "falsey": "", "final": 42}
    assert await interpret_expression(parse_expression("truthy and final"), values) == 42
    assert await interpret_expression(parse_expression("falsey and final"), values) == ""
    assert await interpret_expression(parse_expression("truthy or final"), values) == "yes"
    assert await interpret_expression(parse_expression("falsey or final"), values) == 42


@pytest.mark.asyncio
async def test_boolean_operations_skip_unselected_operands() -> None:
    """Resolver calls stop as soon as the Boolean result is determined."""
    resolver = RecordingResolver({"first": False})
    assert await interpret_expression(parse_expression("first and skipped"), resolver) is False
    assert resolver.names == [VarName("first")]


@pytest.mark.asyncio
async def test_conditional_evaluates_condition_then_one_branch() -> None:
    """Runtime order starts at the condition despite source-order AST children."""
    truthy = RecordingResolver({"condition": True, "when_true": "yes", "when_false": "no"})
    falsey = RecordingResolver({"condition": False, "when_true": "yes", "when_false": "no"})
    source = "when_true if condition else when_false"
    assert await interpret_expression(parse_expression(source), truthy) == "yes"
    assert truthy.names == [VarName("condition"), VarName("when_true")]
    assert await interpret_expression(parse_expression(source), falsey) == "no"
    assert falsey.names == [VarName("condition"), VarName("when_false")]


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [False, 0, "", (), []])
async def test_coalesce_retains_non_null_falsey_values(value: object) -> None:
    """Only None selects the coalescing fallback expression."""
    result = await interpret_expression(
        parse_expression("value ?? fallback"),
        {"value": value, "fallback": "fallback"},
    )
    assert result == value


@pytest.mark.asyncio
async def test_coalesce_evaluates_fallback_for_none() -> None:
    """A resolved null left value selects and resolves the right side."""
    values = {"value": None, "fallback": 42}
    assert await interpret_expression(parse_expression("value ?? fallback"), values) == 42


@pytest.mark.asyncio
async def test_truth_protocol_failure_becomes_structured_cause() -> None:
    """Truth-testing failures gain the logical node's source context."""
    failure = RuntimeError("truth failed")

    class BrokenTruth:
        def __bool__(self) -> bool:
            raise failure

    with pytest.raises(LclEvaluationError) as caught:
        await interpret_expression(parse_expression("not value"), {"value": BrokenTruth()})
    assert caught.value.__cause__ is failure


@pytest.mark.asyncio
async def test_recorders_are_independent_and_fail_on_unexpected_reads() -> None:
    """Each resolver reports its own successful and failed lookups."""
    first = RecordingResolver({"chosen": 1})
    other = RecordingResolver({})
    node = parse_expression("chosen")
    assert await interpret_expression(node, first) == 1
    assert other.names == []
    with pytest.raises(KeyError, match="missing"):
        await other.resolve(VarName("missing"), span=node.span)
    assert first.names == [VarName("chosen")]
    assert other.names == [VarName("missing")]

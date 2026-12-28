"""Verify real expressions against detached Python and manual declarations."""

from datetime import date, timedelta
from enum import StrEnum
from typing import Literal, Self

import pytest

from lclang.lang.analysis import AnalysisOptions, analyze_expression
from lclang.lang.analysis.inference_state import describe_type
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
    TypeSnapshot,
)


class TaskState(StrEnum):
    """Distinct states of one task."""

    SUCCESS = "Success"
    ERROR = "Error"
    FAILURE = "Failure"


class StateGroup(StrEnum):
    """Groups with the same member names but different identities."""

    SUCCESS = "SuccessGroup"
    FAILURE = "FailureGroup"


class TaskDependency:
    """Declare dependency operations that the analyzer must never run."""

    def __and__(self, other: Self) -> Self:
        """Represent a dependency on both tasks."""
        raise AssertionError

    def __or__(self, other: Self) -> Self:
        """Allow either dependency to be satisfied."""
        raise AssertionError

    def __invert__(self) -> Self:
        """Negate a dependency."""
        raise AssertionError


class TaskReference:
    """Represent a task before selecting a date or state."""

    async def on(self, day: date) -> Self:
        raise AssertionError

    def require(self, required: TaskState | StateGroup | list[TaskState]) -> TaskDependency:
        raise AssertionError

    @classmethod
    def from_name(cls, name: str) -> Self:
        raise AssertionError

    @staticmethod
    def select(book: Literal["UK", "HK"]) -> str:
        raise AssertionError


class Dependencies:
    """Locate task references by name."""

    def task(self, name: str) -> TaskReference:
        raise AssertionError


@pytest.fixture(scope="module")
def catalog() -> TypeSnapshot:
    """Describe task references without creating any tasks or dependencies."""
    environment = TypeEnvironment()
    environment.define_enum("TaskState", TaskState)
    environment.define_enum("StateGroup", StateGroup)
    environment.define_class(TaskReference)
    environment.define_class(TaskDependency)
    environment.define_namespace("dep", Dependencies)
    environment.define_variable("factory", type[TaskReference])
    environment.define_variable("prices", TaskReference)
    environment.define_variable("day", date)
    environment.define_variable("delta", timedelta)
    environment.define_variable("env.PORT", int)
    environment.define_variable("key", str)
    environment.define_variable("args", list[str])
    for name in ("a", "b", "c"):
        environment.define_variable(name, TaskDependency)
    return environment.freeze()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("prices.require(TaskState.SUCCESS)", "TaskDependency"),
        ("prices.require(StateGroup.SUCCESS)", "TaskDependency"),
        ("prices.require([TaskState.ERROR, TaskState.FAILURE])", "TaskDependency"),
        ('dep.task("prices").on(day).require(required=StateGroup.SUCCESS)', "TaskDependency"),
        ('factory.from_name("prices").on(day=day)', "TaskReference"),
        ("dep.task(*args)", "TaskReference"),
        ("factory.select('UK')", "str"),
        ("a & (b | c)", "TaskDependency"),
        ("~a", "TaskDependency"),
        ("abs(delta)", "timedelta"),
        ("divmod(delta, delta)", "tuple[int, timedelta]"),
        ("sorted([1, 2])", "list[int]"),
        ("iter.collect(['a', 'b'])", "list[str]"),
        ("env.get('PORT')", "int"),
        ("env.get('PORT', '3000')", "int"),
        ("env.get(name='UNKNOWN', default=0)", "str | int"),
        ("env.get(key)", "Unknown"),
        ("day - day", "timedelta"),
    ],
)
def test_resolve_calls_and_operators(text: str, expected: str, catalog: TypeSnapshot) -> None:
    """Follow bound return types, including asynchronous and generic signatures."""
    result = analyze_expression(text, environment=catalog)
    assert not result.diagnostics
    assert describe_type(result.expression_types[0].type) == expected


@pytest.mark.parametrize(
    ("text", "code", "fragment"),
    [
        ('prices.require("Success")', "LCL152191", '"Success"'),
        ("prices.require(TaskState.SUCESS)", "LCL151321", "SUCESS"),
        ("prices.require(123)", "LCL152191", "123"),
        (
            "prices.require([TaskState.ERROR, StateGroup.FAILURE])",
            "LCL152191",
            "StateGroup.FAILURE",
        ),
        ("prices.on('today')", "LCL152191", "'today'"),
        ("factory.select('US')", "LCL152191", "'US'"),
        ("prices.on()", "LCL152271", "prices.on()"),
        ("prices.on(day, day=day)", "LCL152441", "day"),
        ("prices.on(day, extra=1)", "LCL152442", "1"),
        ("3()", "LCL152161", "3"),
        ("abs('y')", "LCL152192", "'y'"),
        ("a & 123", "LCL153191", "a & 123"),
        ("unknown(1)", "LCL151311", "unknown"),
    ],
)
def test_call_issue_locations(text: str, code: str, fragment: str, catalog: TypeSnapshot) -> None:
    """Locate the incompatible argument or element and suppress secondary errors."""
    result = analyze_expression(text, environment=catalog)
    (issue,) = result.diagnostics
    assert issue.code == code and issue.severity == "error"
    assert issue.span and text[issue.span.start.offset : issue.span.end.offset] == fragment
    if code == "LCL152191":
        assert issue.expected_type and issue.actual_type


def test_only_explicit_public_enum_spellings_can_relax_to_warnings() -> None:
    """Compatibility mode never reads the runtime StrEnum value."""
    env = TypeEnvironment()
    state = TypeDescriptor("enum", name="Status")
    env.define_enum(
        "Status", members=[MemberSpec("OK", state, kind="enum_member", public_value="ok")]
    )
    env.define_function(
        "accept",
        signatures=[
            CallableSignature([ParameterSpec("state", state)], TypeDescriptor("named", name="bool"))
        ],
    )
    env.define_variable("input", state)
    env.define_class("Flag")
    env.define_variable("flag", TypeDescriptor("instance", name="Flag"))
    env.define_operator("Flag", "&", [CallableSignature([ParameterSpec("state", state)], state)])
    opts = AnalysisOptions(strict_enums=False)
    snapshot = env.freeze()
    for text in ('accept("ok")', 'flag & "ok"'):
        (warning,) = analyze_expression(text, options=opts, environment=snapshot).diagnostics
        assert warning.code == "LCL152191" and warning.severity == "warning"
    result = analyze_expression('accept("bad")', options=opts, environment=snapshot)
    assert result.diagnostics[0].severity == "error"


def test_dynamic_environment_lookup_without_overrides() -> None:
    """The catalog's default type applies if no scoped value can intervene."""
    env = TypeEnvironment()
    env.define_variable("key", str)
    result = analyze_expression("env.get(key)", environment=env.freeze())
    assert describe_type(result.expression_types[0].type) == "str | None"

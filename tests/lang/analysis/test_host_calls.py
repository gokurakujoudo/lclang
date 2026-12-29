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


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ('env.get("PORT")', "str | None"),
        ("env.get(key)", "str | None"),
        ('env.get("PORT", 0)', "str | int"),
        ("env.get(default=0, name=key)", "str | int"),
    ],
)
def test_environment_lookup_without_overrides(expression: str, expected: str) -> None:
    """Static and dynamic names retain the bound default type without a scoped override."""
    env = TypeEnvironment()
    env.define_variable("key", str)
    result = analyze_expression(expression, environment=env.freeze())
    assert not result.diagnostics
    assert describe_type(result.expression_types[0].type) == expected


@pytest.mark.parametrize("expose_alias", [False, True])
def test_calendar_parameters_and_aliases_keep_their_nominal_identity(expose_alias: bool) -> None:
    """A foreign enum with the same short name and values cannot supply a calendar day."""
    from lclang.utils.calendar import DayType as CalendarDayType

    class DayType(StrEnum):
        Holiday = "Holiday"

    def classify(value: CalendarDayType) -> CalendarDayType:
        raise AssertionError("No callback should run during analysis.")

    def inspect_class(value: type[CalendarDayType]) -> bool:
        raise AssertionError("No callback should run during analysis.")

    host = TypeEnvironment()
    host.define_function("classify", classify)
    host.define_function("inspect_class", inspect_class)
    host.define_variable("selected", CalendarDayType)
    host.define_enum("LocalDay", DayType)
    if expose_alias:
        host.define_enum("Kind", CalendarDayType)
    snapshot = host.freeze()
    member = TypeDescriptor("enum", name="calendars.DayType")
    owner = TypeDescriptor("class", name="calendars.DayType")
    assert snapshot.bindings["selected"].type == member
    assert snapshot.bindings["LocalDay"].type.name == "DayType"
    for name in ("calendars.DayType", "Kind") if expose_alias else ("calendars.DayType",):
        valid = analyze_expression(
            f"(classify({name}.Holiday), inspect_class({name}), classify(selected))",
            environment=snapshot,
        )
        assert not valid.diagnostics
        assert valid.expression_types[0].type.args == (
            member,
            TypeDescriptor("named", name="bool"),
            member,
        )
        draft = analyze_expression(f"classify({name}.", environment=snapshot)
        cursor = draft.documents[0].syntax.document.span.end
        context = draft.get_context_at(cursor)
        assert context and context.receiver_type == owner and context.expected_type == member
        assert context.signature and context.signature.signatures[0].parameters[0].type == member
        assert {item.label: item.type for item in draft.get_completions_at(cursor)} == {
            "BusinessDay": member,
            "Holiday": member,
            "Undefined": member,
        }
    invalid = analyze_expression(
        "(classify(calendars.DayType), inspect_class(calendars.DayType.Holiday), "
        "classify(LocalDay.Holiday))",
        environment=snapshot,
    )
    assert [(d.code, d.expected_type, d.actual_type) for d in invalid.diagnostics] == [
        ("LCL152191", "calendars.DayType", "type[calendars.DayType]"),
        ("LCL152191", "type[calendars.DayType]", "calendars.DayType"),
        ("LCL152191", "calendars.DayType", "DayType"),
    ]


@pytest.mark.parametrize("replace_enum", [False, True])
def test_calendar_class_alias_and_explicit_enum_publish_different_values(
    replace_enum: bool,
) -> None:
    """Only an explicit declaration replaces the reviewed member values."""
    from lclang.utils.calendar import DayType

    def accept(value: DayType) -> bool:
        raise AssertionError

    host = TypeEnvironment()
    if replace_enum:
        host.define_enum("Kind", DayType)
    else:
        host.define_variable("Kind", type[DayType])
    host.define_function("accept", accept)
    snapshot = host.freeze()
    result = analyze_expression(
        '(accept(Kind.BusinessDay), accept(calendars.DayType.BusinessDay), accept("BusinessDay"))',
        environment=snapshot,
        options=AnalysisOptions(strict_enums=False),
    )
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191"
    assert issue.severity == ("error" if replace_enum else "warning")
    assert issue.expected_type == "calendars.DayType" and issue.actual_type == "str"

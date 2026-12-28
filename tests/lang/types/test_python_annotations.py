"""Host registration via trusted, explicitly selected Python annotations."""

from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, Literal, Self, cast, overload
from weakref import ref

import pytest

from lclang.error import LclValidationError
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeBinding,
    TypeDescriptor,
    TypeEnvironment,
    TypeSnapshot,
    export_type_metadata,
)


class TaskState(StrEnum):
    """States with private storage values."""

    SUCCESS = "private success label"
    FAILURE = "private failure label"


class StateGroup(StrEnum):
    """A distinct enum that shares a member name."""

    SUCCESS = "private group label"


class TaskDependency:
    """Model unary and binary operators with the same spelling."""

    def __and__(self, other: Self) -> Self:
        """Combine dependencies."""
        raise AssertionError("the operator must never run")

    def __add__(self, other: Self) -> Self:
        """Add a dependency."""
        raise AssertionError

    def __pos__(self) -> Self:
        """Accept unary plus."""
        raise AssertionError


class BaseReference:
    """Inherited attribute and getter."""

    code: str
    label = "not a declaration"

    @property
    def created(self) -> datetime:
        """Report the creation time."""
        raise AssertionError("do not call the getter")


class TaskReference(BaseReference):
    """Task methods for checking receiver binding."""

    name: str
    _private: int

    def on(self, day: date) -> TaskReference:
        """Choose a business day."""
        raise AssertionError

    def require(self, required: TaskState | StateGroup | list[TaskState]) -> TaskDependency:
        """Require an upstream result."""
        raise AssertionError

    @staticmethod
    def parse(code: str) -> int:
        """Parse a task code."""
        raise AssertionError

    @classmethod
    def build(cls, n: int) -> Self:
        """Build a task reference."""
        raise AssertionError

    async def prev_bd(self, d: date) -> date:
        """Find the previous business date."""
        raise AssertionError


class Dependencies:
    """Named dependency factory."""

    def task(self, name: str) -> TaskReference:
        """Select a task by name."""
        raise AssertionError


class Box[T]:
    """Single generic attribute."""

    value: T


def test_class_members_are_extracted_without_creating_an_instance() -> None:
    """Infer methods, properties and enum identities without executing the host."""
    env = TypeEnvironment()
    env.define_variable("prices", TaskReference)
    env.define_class(TaskReference)
    env.define_enum("TaskState", TaskState)
    env.define_enum("StateGroup", StateGroup)
    env.define_namespace("dep", Dependencies)
    env.define_class(TaskDependency)
    snapshot = env.freeze()

    assert snapshot.bindings["prices"].type == TypeDescriptor("instance", name="TaskReference")
    assert set(snapshot.bindings) == {"prices", "TaskState", "StateGroup", "dep"}
    assert (
        snapshot.declarations["dep"].members[0].type.signatures[0].return_type
        == snapshot.bindings["prices"].type
    )
    members = {m.name: m for m in snapshot.declarations["TaskReference"].members}
    assert set(members) == {"name", "code", "created", "on", "require", "parse", "build", "prev_bd"}
    assert members["code"].type.name == "str"
    assert members["created"].kind == "property"
    assert members["created"].type.name == "datetime"
    assert members["prev_bd"].type.signatures[0].return_type.name == "date"
    assert members["parse"].kind == "staticmethod"
    assert members["parse"].type.signatures[0].parameters[0].name == "code"
    assert members["build"].kind == "classmethod"
    assert members["build"].type.signatures[0].return_type.kind == "self"
    assert members["build"].type.signatures[0].parameters[0].name == "n"
    assert members["on"].type.signatures[0].return_type == snapshot.bindings["prices"].type

    require = members["require"].type.signatures[0]
    assert require.return_type == TypeDescriptor("instance", name="TaskDependency")
    assert len(require.parameters) == 1
    state, group, states = require.parameters[0].type.args
    assert state == TypeDescriptor("enum", name="TaskState")
    assert group == TypeDescriptor("enum", name="StateGroup")
    assert states.name == "list" and states.args == (state,)
    assert [m.name for m in snapshot.declarations["TaskState"].members] == ["SUCCESS", "FAILURE"]
    assert "private success" not in repr(snapshot)
    operators = {m.name: m for m in snapshot.declarations["TaskDependency"].members}
    assert operators["&"].kind == "operator"
    assert operators["&"].type.signatures[0].return_type.kind == "self"
    assert {len(s.parameters) for s in operators["+"].type.signatures} == {0, 1}


def test_containers_type_variables_literals_and_callable_parameters() -> None:
    """Nested annotations preserve their arguments and callable modes."""
    env = TypeEnvironment()
    env.define_class(Box)
    env.define_variable("boxes", list[Box[date]])
    env.define_constant("codes", Literal["A", "B"])
    env.define_variable("flags", dict[str, tuple[int, set[date]]])
    env.define_variable("names", tuple[str, ...])
    env.define_variable("result", Annotated[datetime | None, "local metadata"])
    env.define_variable("valid", Callable[[date], bool])
    env.define_variable("run", Callable[..., Awaitable[float]])
    env.define_variable("factory", type[TaskReference])
    env.define_variable("nil", None)
    snapshot = env.freeze()
    bindings = snapshot.bindings
    box = snapshot.declarations["Box"]
    assert box.type_parameters == (TypeDescriptor("typevar", name="T"),)
    assert box.members[0].type == box.type_parameters[0]
    assert bindings["boxes"].type.args[0].args[0].name == "date"
    assert bindings["codes"].type.literals == ("A", "B")
    assert bindings["codes"].kind == "constant"
    assert bindings["flags"].type.args[1].args[1].args[0].name == "date"
    assert bindings["names"].type.args[1].name == "Ellipsis"
    assert bindings["result"].type.args[0].name == "datetime"
    assert bindings["result"].type.args[1] == bindings["nil"].type == TypeDescriptor("none")
    assert bindings["valid"].type.signatures[0].parameters[0].type.name == "date"
    assert bindings["valid"].type.signatures[0].return_type.name == "bool"
    assert bindings["run"].type.signatures[0].return_type.name == "float"
    assert bindings["factory"].type.kind == "class"
    assert snapshot.declarations["TaskReference"].members == ()


def test_manual_signatures_and_members_override_auto_detection() -> None:
    """Explicit signatures bypass introspection and retain unrelated members."""
    env = TypeEnvironment()
    text = TypeDescriptor("named", name="str")
    duration = TypeDescriptor("named", name="timedelta")
    minutes = ParameterSpec(
        "minutes", TypeDescriptor("named", name="int"), kind="keyword_only", required=False
    )
    signature = CallableSignature((minutes,), duration)
    env.define_function("duration", timedelta, signatures=(signature,))
    env.define_class(
        TaskReference, members=[MemberSpec("created", text), MemberSpec("code", duration)]
    )
    env.define_class(TaskDependency)
    override = CallableSignature([], text)
    env.define_operator("TaskDependency", "&", [override])
    snapshot = env.freeze()
    assert snapshot.bindings["duration"].type.signatures == (signature,)
    fields = {m.name: m for m in snapshot.declarations["TaskReference"].members}
    assert fields["created"].type == text and fields["code"].type == duration
    assert fields["on"].type.signatures[0].return_type.name == "TaskReference"
    methods = {m.name: m for m in snapshot.declarations["TaskDependency"].members}
    assert methods["&"].type.signatures == (override,)


@overload
def convert(value: str) -> int: ...


@overload
def convert(value: int) -> str: ...


def convert(value: int | str) -> str | int:
    """Supply overloads with different input and result types."""
    raise AssertionError


def test_parameter_modes_and_overloads_discard_defaults() -> None:
    """Capture omission and parameter order without saving private defaults."""

    def make(day: date, /, tz: str = "secret", *args: float, count: int, **kw: bool) -> datetime:
        raise AssertionError

    env = TypeEnvironment()
    env.define_function("make", make)
    env.define_function("convert", convert)
    snapshot = env.freeze()
    assert "secret" not in repr(snapshot)
    shape = snapshot.bindings["make"].type.signatures[0]
    assert shape.return_type.name == "datetime"
    assert [(p.name, p.kind, p.required) for p in shape.parameters] == [
        ("day", "positional_only", True),
        ("tz", "positional_or_keyword", False),
        ("args", "var_positional", False),
        ("count", "keyword_only", True),
        ("kw", "var_keyword", False),
    ]
    signatures = snapshot.bindings["convert"].type.signatures
    assert [(s.parameters[0].type.name, s.return_type.name) for s in signatures] == [
        ("str", "int"),
        ("int", "str"),
    ]


def test_callable_object_is_neither_read_nor_retained() -> None:
    """Registration reads the unbound call method and then releases the instance."""

    class Host:
        @property
        def __signature__(self) -> object:
            raise AssertionError("never read the instance")

        def __call__(self, day: date) -> bool:
            raise AssertionError("never call the business function")

    env = TypeEnvironment()
    host = Host()
    saved = ref(host)
    env.define_function("valid", host)
    del host
    assert saved() is None
    snapshot = env.freeze()
    assert snapshot.bindings["valid"].type.signatures[0].parameters[0].type.name == "date"


def test_invalid_python_metadata_does_not_register_partial_names() -> None:
    """Reject a non-enum and a non-callable before publishing any binding."""
    env = TypeEnvironment()
    with pytest.raises(LclValidationError):
        env.define_enum("Day", cast(Any, date))
    with pytest.raises(LclValidationError) as invalid:
        env.define_function("fn", cast(Any, 12))
    assert invalid.value.code == "LCL881271"
    assert not env.freeze().bindings


def test_resolved_string_hints_and_opaque_signatures() -> None:
    """Preserve reliable information when a separate declaration is incomplete."""

    def quote(day: date) -> TaskReference:
        raise AssertionError

    quote.__annotations__ = {"day": "date", "return": "TaskReference"}
    env = TypeEnvironment()
    env.define_function("quote", quote)
    env.define_function("duration", timedelta)
    env.define_variable("anything", Any)
    env.define_variable("missing", "Unavailable")
    env.define_variable("invalid_literal", Literal[TaskState.SUCCESS])
    env.define_member("TaskReference", MemberSpec("name", TypeDescriptor("named", name="str")))
    snapshot = env.freeze()
    signature = snapshot.bindings["quote"].type.signatures[0]
    assert signature.parameters[0].type.name == "date"
    assert signature.return_type.name == "TaskReference"
    assert snapshot.declarations["TaskReference"].members[0].type.name == "str"
    for key in ("duration", "anything", "missing", "invalid_literal"):
        assert snapshot.bindings[key].type.kind == "unknown"
    assert len(snapshot.diagnostics) == 4
    for warning in snapshot.diagnostics:
        assert warning.code == "LCL155891"
        assert warning.severity == "warning" and warning.span is None
        assert warning.suggestions
    assert "duration" in snapshot.diagnostics[1].message
    child = TypeEnvironment(base=snapshot)
    child.define_function(
        "duration", signatures=[CallableSignature([], TypeDescriptor("named", name="timedelta"))]
    )
    assert len(child.freeze().diagnostics) == 3
    assert len(snapshot.diagnostics) == 4


def test_class_annotation_failures_and_iterator_termination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Native iterator signals must survive both annotation and signature lookup."""

    def fail(*args: object, **kwargs: object) -> object:
        raise RuntimeError("sensitive details")

    def stop(*args: object, **kwargs: object) -> object:
        raise StopIteration

    env = TypeEnvironment()
    monkeypatch.setattr("lclang.lang.types.python_annotations.get_annotations", fail)
    env.define_class(BaseReference)
    snapshot = env.freeze()
    assert "sensitive details" not in repr(snapshot)
    assert snapshot.declarations["BaseReference"].members[0].type.kind == "unknown"
    monkeypatch.setattr("lclang.lang.types.python_annotations.get_annotations", stop)
    with pytest.raises(StopIteration):
        env.define_namespace("dep", Dependencies)
    monkeypatch.setattr("lclang.lang.types.python_signatures.get_overloads", stop)
    with pytest.raises(StopIteration):
        env.define_function("stop", stop)
    assert not env.freeze().bindings


def test_freezing_never_repeats_registration_time_inspection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multiple snapshots do not need Python annotation or signature readers."""
    reads: list[str] = []

    def inspect_again(*args: object, **kwargs: object) -> object:
        reads.append("unexpected")
        raise AssertionError

    env = TypeEnvironment()
    env.define_class(TaskReference)
    env.define_function("convert", convert)
    monkeypatch.setattr("lclang.lang.types.python_annotations.get_type_hints", inspect_again)
    monkeypatch.setattr("lclang.lang.types.python_signatures.signature", inspect_again)
    assert env.freeze() == env.freeze()
    assert reads == []


def test_implicit_annotation_warnings_respect_masks_and_inheritance() -> None:
    """Public warnings describe only unresolved visible registrations."""
    env = TypeEnvironment()
    env.define_binding(TypeBinding("token", TypeDescriptor("unknown"), masked=True))
    inherited = TypeEnvironment(base=env.freeze())
    inherited.define_variable("token", Any)
    inherited.define_variable("day", date)
    inherited.define_function("missing", timedelta)
    snapshot = inherited.freeze()
    assert snapshot.bindings["token"].masked
    assert len(snapshot.diagnostics) == 1
    assert "token" not in repr(snapshot.diagnostics)
    assert "missing" in snapshot.diagnostics[0].message
    assert "diagnostics" not in export_type_metadata(snapshot)
    assert TypeEnvironment(base=snapshot).freeze().diagnostics == snapshot.diagnostics
    with pytest.raises(LclValidationError):
        TypeSnapshot({}, {}, _unavailable=frozenset({("unknown", None)}))


def test_annotation_warnings_track_the_affected_member_and_table() -> None:
    """Changing another member or a same-named binding cannot fix an annotation."""

    class Missing:
        key: Any

    text = TypeDescriptor("named", name="str")
    fix = MemberSpec("key", text)
    env = TypeEnvironment()
    env.define_class(Missing)
    snapshot = env.freeze()
    assert len(snapshot.diagnostics) == 1
    env.define_member("Missing", fix)
    assert not env.freeze().diagnostics
    derived = TypeEnvironment(base=snapshot)
    derived.define_variable("Missing", str)
    assert derived.freeze().diagnostics == snapshot.diagnostics
    derived.define_member("Missing", MemberSpec("other", text))
    assert derived.freeze().diagnostics == snapshot.diagnostics
    derived.define_member("Missing", fix)
    assert not derived.freeze().diagnostics
    unrelated = TypeEnvironment()
    unrelated.define_variable("Missing", Any)
    other = TypeEnvironment(base=unrelated.freeze())
    other.define_class("Missing")
    assert len(other.freeze().diagnostics) == 1
    other.define_variable("Missing", str)
    assert not other.freeze().diagnostics
    replaced = TypeEnvironment(base=snapshot)
    replaced.define_class("Missing")
    assert not replaced.freeze().diagnostics

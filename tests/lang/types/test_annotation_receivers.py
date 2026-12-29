"""Named annotations, bound methods and unusual host descriptors."""

from collections.abc import Callable
from datetime import date
from enum import EnumType, StrEnum
from typing import Any, Self, cast, overload

import pytest

from lclang.error import LclValidationError
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import (
    MemberSpec,
    TypeBinding,
    TypeDescriptor,
    TypeEnvironment,
    TypeSnapshot,
    export_type_metadata,
)


class State(StrEnum):
    """Task state referenced inside a quoted annotation."""

    DONE = "done"


def test_method_preserves_receiver_name_annotation_and_default_status() -> None:
    """The editor can show an optional receiver without exporting its private default."""

    def inspect_state(current: State = State.DONE) -> bool:
        raise AssertionError

    owner = type("Reader", (), {"inspect_state": inspect_state})
    env = TypeEnvironment()
    env.define_class(owner)
    env.define_variable("Reader", TypeDescriptor("class", name="Reader"))
    env.define_enum("State", State)
    snapshot = env.freeze()
    assert not snapshot.diagnostics
    (member,) = snapshot.declarations["Reader"].members
    assert not member.type.signatures[0].parameters
    expression = analyze_expression("Reader.inspect_state", environment=snapshot)
    (receiver,) = expression.expression_types[0].type.signatures[0].parameters
    assert receiver.name == "current" and not receiver.required
    assert receiver.type == TypeDescriptor("enum", name="State")
    assert not analyze_expression("Reader.inspect_state()", environment=snapshot).diagnostics
    call = "Reader.inspect_state(current=State.DONE)"
    assert not analyze_expression(call, environment=snapshot).diagnostics
    exported = export_type_metadata(snapshot)
    assert exported["schema_version"] == 1
    assert "current" not in repr(exported)
    assert "done" not in repr(exported)


def test_receiver_only_type_reference_is_validated_and_masked() -> None:
    """A type used only in the receiver position still belongs to the same catalog."""

    def inspect_state(current: State) -> bool:
        raise AssertionError

    env = TypeEnvironment()
    env.define_class(type("Reader", (), {"inspect_state": inspect_state}))
    env.define_binding(TypeBinding("secret", TypeDescriptor("class", name="Reader"), masked=True))
    snapshot = env.freeze()
    assert set(snapshot.declarations) == {"Reader", "State"}
    with pytest.raises(LclValidationError) as error:
        TypeSnapshot({"Reader": snapshot.declarations["Reader"]}, snapshot.bindings)
    assert error.value.code == "LCL881251"
    assert export_type_metadata(snapshot) == {
        "schema_version": 1,
        "declarations": {},
        "bindings": {},
    }


def test_public_method_does_not_export_a_masked_receiver_type() -> None:
    """A hidden receiver alone cannot republish a masked type or its members."""

    def inspect_state(current: State) -> bool:
        raise AssertionError

    env = TypeEnvironment()
    state = TypeDescriptor("enum", name="State")
    member = MemberSpec("DONE", state, kind="enum_member", public_value="private detail")
    env.define_enum("State", State, members=[member])
    env.define_class(type("Reader", (), {"inspect_state": inspect_state}))
    env.define_variable("reader", TypeDescriptor("instance", name="Reader"))
    masked = TypeEnvironment(base=env.freeze())
    masked.define_binding(TypeBinding("State", state, kind="enum", masked=True))
    exported = export_type_metadata(masked.freeze())
    assert "Reader" in repr(exported) and "inspect_state" in repr(exported)
    assert "State" not in repr(exported) and "private detail" not in repr(exported)


def test_variadic_method_accepts_zero_or_more_arguments_through_class() -> None:
    """A variadic receiver shares its slot with all positional arguments."""

    def count(*args: object) -> int:
        return len(args)

    env = TypeEnvironment()
    env.define_class(type("Counter", (), {"count": count}))
    env.define_variable("Counter", TypeDescriptor("class", name="Counter"))
    snapshot = env.freeze()
    (method,) = snapshot.declarations["Counter"].members
    assert method.type.signatures[0].parameters[0].kind == "var_positional"
    result = analyze_expression("Counter.count(1, 2)", environment=snapshot)
    assert not result.diagnostics and result.expression_types[0].type.name == "int"


def test_forward_names_inside_generic_arguments_and_overloads() -> None:
    """A quoted type inside a generic resolves like the same top-level hint."""

    class Host:
        @overload
        def lookup(self, rows: list["State"]) -> dict[str, "Host"]: ...  # noqa: UP037
        @overload
        def lookup(self, rows: int) -> int: ...
        def lookup(self, rows: list[State] | int) -> dict[str, Host] | int:
            raise AssertionError

    env = TypeEnvironment()
    env.define_class(Host)

    def check(fn: Callable[[State], bool]) -> None:
        raise AssertionError

    check.__annotations__ = {"fn": Callable[["State"], bool], "return": None}  # noqa: UP037
    env.define_function("check", check)
    param = env.freeze().bindings["check"].type.signatures[0].parameters[0]
    assert param.type.signatures[0].parameters[0].type.name == "State"
    signature = env.freeze().declarations["Host"].members[0].type.signatures[0]
    assert signature.parameters[0].type.args[0] == TypeDescriptor("enum", name="State")
    assert signature.return_type.args[1] == TypeDescriptor("instance", name="Host")


def test_individually_bound_functions_resolve_the_local_owner() -> None:
    """A standalone method has a concrete Self even without a class registration."""

    class Local:
        @classmethod
        def create(cls) -> Self:
            raise AssertionError

        def choose(self, values: list[Local]) -> Local:
            raise AssertionError

    Local.choose.__annotations__ = {"values": "list[Local]", "return": "Local"}
    env = TypeEnvironment()
    env.define_function("choose", Local().choose)
    env.define_function("create", Local.create)
    bindings = env.freeze().bindings
    owner = TypeDescriptor("instance", name="Local")
    assert bindings["create"].type.signatures[0].return_type == owner
    signature = bindings["choose"].type.signatures[0]
    assert signature.return_type == owner and signature.parameters[0].type.args == (owner,)


def test_non_function_getters_and_enum_overrides_are_not_run() -> None:
    """Custom metadata properties and the truth value of a getter are untrusted."""
    reads: list[str] = []

    class Getter:
        def __bool__(self) -> bool:
            reads.append("bool")
            return True

        def __call__(self, obj: object) -> date:
            raise AssertionError

    def get_annotations(obj: object) -> dict[str, type]:
        reads.append("annotations")
        return {"return": date}

    getter = type("ReadingGetter", (Getter,), {"__annotations__": property(get_annotations)})()

    class Host:
        day = property(cast(Any, getter))

    def members(cls: type) -> object:
        reads.append("members")
        raise AssertionError

    class Meta(EnumType):
        @property
        def __members__(cls) -> Any:
            return members(cls)

    class Custom(StrEnum, metaclass=Meta):
        OK = "ok"

    env = TypeEnvironment()
    env.define_class(Host)
    env.define_enum("Custom", Custom)
    assert reads == []
    snap = env.freeze()
    assert snap.declarations["Custom"].members[0].name == "OK"
    assert snap.declarations["Host"].members[0].type.kind == "unknown"


def test_static_operator_retains_its_argument_and_kind() -> None:
    """Operator spelling is independent of the receiver convention."""

    class Flag:
        @staticmethod
        def __and__(other: int) -> int:
            raise AssertionError

    env = TypeEnvironment()
    env.define_class(Flag)
    op = env.freeze().declarations["Flag"].members[0]
    assert (op.kind, op.name) == ("operator", "&")
    assert op.type.signatures[0].parameters[0].type.name == "int"


def test_primitive_class_object_is_distinct_from_an_instance() -> None:
    """Ordinary types and references to the classes themselves retain distinct shapes."""
    env = TypeEnvironment()
    env.define_variable("day", date)
    env.define_variable("factory", type[date])
    bindings = env.freeze().bindings
    assert bindings["factory"].type == TypeDescriptor(
        "generic", name="type", args=[bindings["day"].type]
    )


def test_real_classes_bypass_custom_class_properties_during_registration() -> None:
    """Even a metaclass defining __class__ cannot observe simple type extraction."""
    seen: list[str] = []

    def observe(cls: type) -> type:
        seen.append("read")
        raise RuntimeError

    def identity(value: object) -> object:
        raise AssertionError

    owner = type("Meta", (type,), {"__class__": property(observe)})("Owner", (), {})
    identity.__annotations__ = {"value": owner, "return": owner}

    class Attr:
        x: object

        @property
        def y(self) -> object:
            raise AssertionError

    Attr.__annotations__ = {"x": owner}
    getter: Any = Attr.y
    getter.fget.__annotations__ = {"return": owner}

    def mixed(value: object, other: list[Attr]) -> object:
        raise AssertionError

    mixed.__annotations__ = {"value": owner, "other": list["State"], "return": owner}  # noqa: UP037
    env = TypeEnvironment()
    env.define_class(owner)
    env.define_class(Attr)
    env.define_function("mixed", mixed)
    env.define_variable("item", owner)
    env.define_constant("origin", owner)
    env.define_function("select_item", identity)
    snapshot = env.freeze()
    shape = snapshot.bindings["select_item"].type.signatures[0]
    assert shape.return_type == shape.parameters[0].type == snapshot.bindings["item"].type
    assert shape.return_type == snapshot.bindings["origin"].type
    assert [m.type for m in snapshot.declarations["Attr"].members] == [shape.return_type] * 2
    assert snapshot.bindings["mixed"].type.signatures[0].return_type == shape.return_type
    assert seen == []

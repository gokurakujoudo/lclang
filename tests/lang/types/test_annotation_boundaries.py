"""Registration boundaries for callable objects, enum aliases and nested results."""

from collections.abc import Awaitable
from datetime import date
from enum import StrEnum
from typing import Any, cast, overload

import pytest

from lclang.error import LclValidationError
from lclang.lang.types import TypeDescriptor, TypeEnvironment


def test_callable_descriptors_never_run_instance_getters() -> None:
    """Static access to a callable descriptor cannot inspect its receiver."""
    reads: list[str] = []

    def report_type(instance: object) -> type:
        reads.append("class")
        return type(instance)

    class Descriptor:
        @property
        def __signature__(self) -> object:
            reads.append("signature")
            raise AssertionError

        def __get__(self, instance: object, owner: type) -> object:
            reads.append("get")
            raise AssertionError

        def __call__(self, d: date) -> bool:
            reads.append("call")
            raise AssertionError

    value = type("HostDescriptor", (Descriptor,), {"__class__": property(report_type)})()

    class Container:
        method = value

    env = TypeEnvironment()
    env.define_function("valid", value)
    env.define_class(Container)
    with pytest.raises(LclValidationError):
        env.define_variable("mistaken_value", value)
    with pytest.raises(LclValidationError):
        env.define_class(cast(Any, value))
    assert reads == []
    assert env.freeze().bindings["valid"].type.signatures[0].parameters[0].name == "d"


def test_class_constructor_skips_custom_metaclass_getters() -> None:
    """Only the declared constructor supplies a signature for a host class."""
    reads: list[str] = []

    def record_read(cls: type) -> object:
        reads.append("class metadata")
        raise AssertionError

    def initialize(instance: object, code: str) -> None:
        raise AssertionError

    initialize.__annotations__ = {"code": "str", "return": "None"}
    keys = ("__type_params__", "__name__", "__signature__", "__parameters__")
    metaclass = type("Meta", (type,), {key: property(record_read) for key in keys})
    ticket = metaclass("Ticket", (), {"__annotations__": {"code": float}, "__init__": initialize})

    env = TypeEnvironment()
    env.define_class(ticket)
    env.define_function("ticket", ticket)
    assert reads == []
    signature = env.freeze().bindings["ticket"].type.signatures[0]
    assert [p.name for p in signature.parameters] == ["code"]
    assert signature.parameters[0].type.name == "str"
    assert signature.return_type == TypeDescriptor("instance", name="Ticket")


def test_static_and_class_call_implementations_bind_correctly() -> None:
    """A static call has no receiver and a class call receives the class."""

    class Static:
        @staticmethod
        def __call__(value: int) -> date:
            raise AssertionError

    class ClassCall:
        @classmethod
        def __call__(cls, value: int) -> date:
            raise AssertionError

    env = TypeEnvironment()
    env.define_function("static", Static())
    env.define_function("class_call", ClassCall())
    for binding in env.freeze().bindings.values():
        assert [p.name for p in binding.type.signatures[0].parameters] == ["value"]
        assert binding.type.signatures[0].return_type.name == "date"


@pytest.mark.parametrize("key", ["__dict__", "__bases__"])
def test_custom_metaclass_layout_never_triggers_member_discovery(key: str) -> None:
    """Skip enumeration if discovering attributes would execute a property."""
    reads: list[str] = []

    def observe(cls: type) -> object:
        reads.append(key)
        raise AssertionError

    metaclass = type("Meta", (type,), {key: property(observe)})
    host = metaclass("Host", (), {})
    env = TypeEnvironment()
    env.define_class(host)
    assert env.freeze().declarations["Host"].members == ()
    assert not reads


def test_ordinary_lookup_failure_leaves_an_unknown_signature() -> None:
    """Invalid runtime signature metadata cannot expose a default or traceback."""

    def unreadable() -> int:
        raise AssertionError

    unreadable.__annotations__ = {"return": "int"}
    vars(unreadable)["__signature__"] = "private"
    env = TypeEnvironment()
    env.define_function("fn", unreadable)
    assert env.freeze().bindings["fn"].type.kind == "unknown"


def test_bound_method_overloads_have_no_receiver_argument() -> None:
    """An exposed bound overload has exactly the parameters its caller supplies."""

    class Scores:
        @overload
        def score(self, value: float) -> float: ...
        @overload
        def score(self, value: str) -> int: ...
        def score(self, value: float | str) -> float:
            raise AssertionError

    env = TypeEnvironment()
    env.define_function("score", Scores().score)
    first, second = env.freeze().bindings["score"].type.signatures
    assert [p.name for p in first.parameters] == ["value"]
    assert [p.name for p in second.parameters] == ["value"]
    assert first.return_type.name == "float" and second.return_type.name == "int"


def test_awaiting_follows_each_alternative_to_its_final_result() -> None:
    """Match the interpreter's repeated waiting on nested awaitables."""

    def query() -> Awaitable[Awaitable[date]] | None:
        raise AssertionError

    env = TypeEnvironment()
    env.define_function("query", query)
    result = env.freeze().bindings["query"].type.signatures[0].return_type
    assert result.args == (TypeDescriptor("named", name="date"), TypeDescriptor("none"))


def test_overloaded_class_method_retains_each_public_signature() -> None:
    """Read the underlying function of a classmethod wrapped by overload."""

    class Factory:
        @overload
        @classmethod
        def make(cls, value: str) -> int: ...

        @overload
        @classmethod
        def make(cls, value: int) -> str: ...

        @classmethod
        def make(cls, value: int | str) -> int | str:
            raise AssertionError

    env = TypeEnvironment()
    env.define_function("make", Factory.make)
    env.define_class(Factory)
    snapshot = env.freeze()
    function = snapshot.bindings["make"].type
    assert snapshot.declarations["Factory"].members[0].type == function
    assert [s.return_type.name for s in function.signatures] == ["int", "str"]
    assert [s.parameters[0].name for s in function.signatures] == ["value", "value"]


class State(StrEnum):
    """Python enum bound to a different LCL name."""

    SUCCESS = "success"


def test_enum_alias_and_parameter_preserve_the_same_declaration() -> None:
    """A visible name and a Python hint can point to the same enum identity."""

    def test_state(state: State) -> bool:
        raise AssertionError

    env = TypeEnvironment()
    env.define_variable("status", State)
    env.define_enum("TaskState", State)
    env.define_function("check", test_state)
    snapshot = env.freeze()
    param = snapshot.bindings["check"].type.signatures[0].parameters[0]
    assert param.type == snapshot.bindings["TaskState"].type == snapshot.bindings["status"].type
    assert tuple(snapshot.declarations) == ("State",)
    assert snapshot.declarations["State"].members[0].name == "SUCCESS"


@pytest.mark.parametrize("bad", [None, False, "", {}])
def test_invalid_signature_collections_cannot_silently_enable_inspection(bad: object) -> None:
    """Reject untyped arguments even when the callable has a usable signature."""
    env = TypeEnvironment()
    with pytest.raises(LclValidationError) as failure:
        env.define_function("function", len, signatures=cast(Any, bad))
    assert failure.value.code == "LCL881271"
    assert not env.freeze().bindings

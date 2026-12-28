"""Quoted Python annotations remain bound to type parameters from their own scope."""

from __future__ import annotations

from lclang.lang.types import TypeDescriptor, TypeEnvironment


class Box[T]:
    """Generic container with postponed field and method annotations."""

    item: T

    def replace(self, value: T) -> T:
        """Use the class variable on input and output."""
        raise AssertionError


def choose[T](values: list[T]) -> T:
    """Preserve the type variable inside a container."""
    raise AssertionError


def test_resolving_postponed_hints_uses_the_owner_and_function_parameters() -> None:
    """A generic variable retains the same name through postponed evaluation."""
    env = TypeEnvironment()
    env.define_class(Box)
    env.define_function("choose", choose)
    snapshot = env.freeze()
    expected = TypeDescriptor("typevar", name="T")
    definition = snapshot.declarations["Box"]
    assert definition.type_parameters == (expected,)
    assert definition.members[0].type == expected
    method = definition.members[1].type.signatures[0]
    assert method.parameters[0].type == method.return_type == expected
    function = snapshot.bindings["choose"].type.signatures[0]
    assert function.parameters[0].type.args == (expected,)
    assert function.return_type == expected

"""Expand trusted type aliases without retaining Python annotation objects."""

from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any, TypeAliasType, TypeVar, cast

import pytest

from lclang.error import LclValidationError
from lclang.lang.types import MemberSpec, TypeDescriptor, TypeEnvironment, export_type_metadata

type Count = int
type Batch[T] = list[T]
type Counts = Batch[Count]
type Nested[T] = dict[str, Batch[T]]
type Later = Awaitable[Count]
type Tree = int | list[Tree]
type Identity[T] = T


class Ticket:
    """A declared class that also appears inside type[Alias]."""


type Order = Ticket


if TYPE_CHECKING:
    Missing = str

type Broken = Missing


class Stop(type):
    """Signal iterator termination when Python reads a deferred alias."""

    def __getattr__(cls, name: str) -> type:
        """Propagate termination for the requested attribute."""
        raise StopIteration(name)


class Payload(metaclass=Stop):
    """Provide the missing class to static checkers only."""

    if TYPE_CHECKING:

        class Data:
            """A type visible only to static checkers."""


type Retired = Payload.Data


def test_registering_aliases_matches_direct_annotations_and_json() -> None:
    """Keep type arguments and version 1 metadata identical after expansion."""
    host = TypeEnvironment()
    host.define_variable("count", Count, description="Size.")
    host.define_constant("values", Counts)
    host.define_variable("nested", Nested[Count])
    host.define_variable("stack", Batch[Batch[int]])
    host.define_variable("ticket", type[Order])
    direct = TypeEnvironment()
    direct.define_variable("count", int, description="Size.")
    direct.define_constant("values", list[int])
    direct.define_variable("nested", dict[str, list[int]])
    direct.define_variable("stack", list[list[int]])
    direct.define_variable("ticket", type[Ticket])
    snapshot = host.freeze()
    assert not snapshot.diagnostics and snapshot == direct.freeze()
    metadata = export_type_metadata(snapshot)
    assert metadata["schema_version"] == 1
    assert metadata == export_type_metadata(direct.freeze())


def test_missing_and_recursive_aliases_preserve_known_parts_and_manual_overrides() -> None:
    """Limit an unresolved annotation to the affected part of a field."""

    class Request:
        amount: Broken
        tree: Tree

    host = TypeEnvironment()
    host.define_class(Request, members=[MemberSpec("amount", TypeDescriptor("named", name="int"))])
    host.define_constant("invalid", Broken)
    host.define_variable("incomplete", Batch)
    snapshot = host.freeze()
    fields = {field.name: field.type for field in snapshot.declarations["Request"].members}
    assert fields["amount"].name == "int"
    tree = fields["tree"]
    assert tree.kind == "union" and tree.args[0].name == "int"
    assert tree.args[1].name == "list" and tree.args[1].args[0].kind == "unknown"
    assert snapshot.bindings["invalid"].type.kind == "unknown"
    assert snapshot.bindings["incomplete"].type.kind == "unknown"
    assert [d.code for d in snapshot.diagnostics] == ["LCL155891"] * 3


def test_alias_registration_preserves_awaited_results() -> None:
    """Expose the awaited type even when the alias wraps the awaitable."""

    def get() -> Later:
        raise AssertionError

    def generic() -> Identity[Later]:
        raise AssertionError

    host = TypeEnvironment()
    host.define_function("get", get)
    host.define_function("generic", generic)
    snapshot = host.freeze()
    assert not snapshot.diagnostics
    (signature,) = snapshot.bindings["get"].type.signatures
    assert signature.return_type == TypeDescriptor("named", name="int")
    assert snapshot.bindings["generic"].type.signatures == (signature,)


def test_failed_alias_keeps_control_flow_and_publishes_nothing() -> None:
    """Python iterator termination remains visible to the host."""
    host = TypeEnvironment()
    with pytest.raises(StopIteration, match="Data"):
        host.define_constant("retired", Retired)
    assert host.freeze() == TypeEnvironment().freeze()


def test_expansion_budget_limits_repeated_nesting() -> None:
    """An acyclic but impractically deep argument stops before stack exhaustion."""
    value: object = int
    for _ in range(100):
        value = cast(Any, Identity)[value]
    host = TypeEnvironment()
    host.define_variable("deep", value)
    snapshot = host.freeze()
    assert snapshot.bindings["deep"].type.kind == "unknown"
    assert [d.code for d in snapshot.diagnostics] == ["LCL155891"]


def test_dynamic_alias_preserves_a_free_type_parameter() -> None:
    """Only substitute variables owned by the alias."""
    alias = cast(Any, TypeAliasType)("Item", TypeVar("T"))
    host = TypeEnvironment()
    host.define_variable("items", alias)
    snapshot = host.freeze()
    assert not snapshot.diagnostics
    assert snapshot.bindings["items"].type == TypeDescriptor("typevar", name="T")


@pytest.mark.parametrize("kind", ["variable", "constant"])
def test_rejected_binding_leaves_no_inferred_names_or_identities(kind: str) -> None:
    """A failed registration must allow a different class with the same name."""
    host = TypeEnvironment()
    host.define_variable("taken", int)
    before = host.freeze()
    declare = host.define_variable if kind == "variable" else host.define_constant
    with pytest.raises(LclValidationError):
        declare("taken", tuple[Order, Broken])
    assert host.freeze() == before
    declare("fresh", type("Ticket", (), {}), description="Replacement ticket.")
    binding = host.freeze().bindings["fresh"]
    assert binding.type.name == "Ticket" and binding.description == "Replacement ticket."
    assert binding.kind == kind

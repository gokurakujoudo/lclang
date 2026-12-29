"""Reject incompatible Python classes before publishing annotations."""

import gc
from enum import Enum
from typing import cast
from weakref import ref

import pytest

from lclang.error import LclValidationError
from lclang.lang.types import TypeDescriptor, TypeEnvironment, TypeSnapshot, export_type_metadata


class Market:
    """Calendar provider with one day classification."""

    class DayType(Enum):
        """Only this provider knows member A."""

        A = "A"


class Office:
    """Second provider with its own classification."""

    class DayType(Enum):
        """Only this provider knows member B."""

        B = "B"


@pytest.mark.parametrize("derive", [False, True])
def test_alias_and_variable_cannot_conflate_two_python_enums(derive: bool) -> None:
    """Both registration orders keep the first definition and permit a valid retry."""
    first = Market.DayType
    second = Office.DayType
    parent = TypeEnvironment()
    parent.define_enum("Market", first)
    before = parent.freeze()
    host = TypeEnvironment(base=before) if derive else parent
    with pytest.raises(LclValidationError) as error:
        host.define_variable("other", second)
    assert error.value.code == "LCL881241"
    assert host.freeze() == before
    host.define_variable("other", first)
    assert host.freeze().bindings["other"].type == before.bindings["Market"].type

    reverse = TypeEnvironment()
    reverse.define_constant("other", second)
    with pytest.raises(LclValidationError) as error:
        reverse.define_enum("Market", first)
    assert error.value.code == "LCL881241"
    reverse.define_enum("Market", second)
    assert [m.name for m in reverse.freeze().declarations["DayType"].members] == ["B"]


def test_conflicting_signature_rejects_registration_atomically() -> None:
    """A conflict discovered inside an inspected signature cannot turn into a warning."""
    first = Market.DayType
    second = Office.DayType

    def take(value: object) -> bool:
        raise AssertionError("Registration must never call business code.")

    take.__annotations__ = {"value": first, "return": second}
    host = TypeEnvironment()
    with pytest.raises(LclValidationError) as error:
        host.define_function("take", take)
    assert error.value.code == "LCL881241"
    snapshot = host.freeze()
    assert not snapshot.diagnostics and not snapshot.bindings and not snapshot.declarations
    host.define_variable("other", second)
    take.__annotations__ = {"value": first, "return": bool}
    with pytest.raises(LclValidationError) as conflict:
        host.define_function("take", take)
    assert conflict.value.code == "LCL881241"
    take.__annotations__ = {"value": second, "return": bool}
    host.define_function("take", take)
    assert host.freeze().bindings["take"].type.signatures[0].parameters[0].type.name == "DayType"


def test_python_class_and_nested_member_conflicts_do_not_poison_registrations() -> None:
    """Validate class identities in nested member annotations and direct registrations."""
    first = type("BDCalendar", (), {})
    second = type("BDCalendar", (), {})
    namespace = type("Provider", (), {"__annotations__": {"calendar": second}})
    host = TypeEnvironment()
    host.define_class(first)
    snapshot = host.freeze()
    child = TypeEnvironment(base=snapshot)
    with pytest.raises(LclValidationError) as error:
        child.define_class(second)
    assert error.value.code == "LCL881241"
    with pytest.raises(LclValidationError) as problem:
        child.define_namespace("provider", namespace)
    assert problem.value.code == "LCL881241"
    assert child.freeze() == snapshot
    child.define_class(first)
    child.define_variable("calendar", first)
    assert child.freeze().bindings["calendar"].type == TypeDescriptor(
        "instance", name="host.BDCalendar"
    )


def test_collected_class_cannot_be_replaced_by_a_different_identity() -> None:
    """Only the identifier survives collection and no identity reaches public JSON."""
    source = TypeEnvironment()
    original = type("DayType", (), {})
    reference = ref(original)
    source.define_variable("value", original)
    snapshot = source.freeze()
    metadata = export_type_metadata(snapshot)
    del original
    gc.collect()
    assert reference() is None
    assert export_type_metadata(snapshot) == metadata
    derived = TypeEnvironment(base=snapshot)
    with pytest.raises(LclValidationError) as failure:
        derived.define_variable("other", type("DayType", (), {}))
    assert failure.value.code == "LCL881241"
    assert derived.freeze() == snapshot


def test_invalid_origin_cannot_retain_a_python_class() -> None:
    """A malformed caller cannot inject a strong reference into the origin table."""
    with pytest.raises(LclValidationError) as error:
        TypeSnapshot({}, {}, _origins={"DayType": cast(ref[type], Market.DayType)})
    assert error.value.code == "LCL881251"

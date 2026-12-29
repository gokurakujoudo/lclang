"""Snapshot isolation, declaration replacement and validation failures."""

from dataclasses import FrozenInstanceError

import pytest

from lclang.error import LclValidationError
from lclang.lang.types import (
    MemberSpec,
    TypeBinding,
    TypeDeclaration,
    TypeDescriptor,
    TypeEnvironment,
    TypeSnapshot,
    export_type_metadata,
)
from lclang.utils.calendar import BDCalendar


def test_implicit_and_explicit_calendar_declarations_export_the_same_metadata() -> None:
    """The reason for an empty declaration stays private to the analyzer."""
    host = TypeEnvironment()
    host.define_variable("calendar", BDCalendar)
    annotated = host.freeze()
    host.define_class("BDCalendar")
    explicit = host.freeze()
    exported = export_type_metadata(annotated)
    assert exported == export_type_metadata(explicit)
    assert set(exported) == {"schema_version", "declarations", "bindings"}
    assert exported["schema_version"] == 1
    assert exported["declarations"] == {
        "BDCalendar": {"kind": "class", "description": "", "type_parameters": [], "members": []}
    }


def test_editing_a_derived_environment_preserves_the_base_and_its_siblings() -> None:
    """Extending shared declarations affects only the chosen environment."""
    text = TypeDescriptor("named", name="str")
    integer = TypeDescriptor("named", name="int")
    members = [MemberSpec("name", text), MemberSpec("priority", TypeDescriptor("unknown"))]
    source = TypeEnvironment()
    source.define_class("Task", members=members)
    source.define_variable("task", TypeDescriptor("instance", name="Task"))
    base = source.freeze()
    first = TypeEnvironment(base=base)
    second = TypeEnvironment(base=base)

    members.clear()
    source.define_variable("portfolio", text)
    first.define_member("Task", MemberSpec("priority", integer))
    first.define_member("Task", MemberSpec("label", text))
    first.define_constant("market", text, description="Trading venue.")
    second.define_class("Independent")
    updated = first.freeze()
    other = second.freeze()

    assert set(base.bindings) == {"task"}
    assert set(source.freeze().bindings) == {"task", "portfolio"}
    assert set(updated.bindings) == {"task", "market"}
    assert updated.bindings["market"].description == "Trading venue."
    assert set(other.bindings) == {"task"}
    assert set(other.declarations) == {"Task", "Independent"}
    assert set(updated.declarations) == {"Task"}
    assert [member.name for member in base.declarations["Task"].members] == ["name", "priority"]
    assert base.declarations["Task"].members[1].type.kind == "unknown"
    assert other.declarations["Task"] == base.declarations["Task"]
    fields = updated.declarations["Task"].members
    assert len(fields) == 3
    assert {field.name: field.type.name for field in fields} == {
        "name": "str",
        "priority": "int",
        "label": "str",
    }


def test_snapshots_are_read_only_through_both_mappings_and_their_records() -> None:
    """Consumers cannot mutate either the public maps or their contents."""
    environment = TypeEnvironment()
    before = environment.freeze()
    environment.define_class("Task")
    environment.define_variable("task", TypeDescriptor("instance", name="Task"))
    after = environment.freeze()
    assert not before.declarations and not before.bindings
    with pytest.raises(TypeError):
        after.declarations["Extra"] = TypeDeclaration("Extra", "class")  # type: ignore[index]
    with pytest.raises(TypeError):
        after.bindings["other"] = TypeBinding("other", TypeDescriptor("unknown"))  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        after.bindings["task"].masked = True  # type: ignore[misc]
    assert not after.bindings["task"].masked
    assert set(after.declarations) == {"Task"}
    assert set(after.bindings) == {"task"}


def test_duplicate_registrations_leave_existing_declarations_unchanged() -> None:
    """A rejected type or binding preserves the original metadata."""
    environment = TypeEnvironment()
    environment.define_class("Task", description="Template.")
    environment.define_variable("task", TypeDescriptor("instance", name="Task"))
    with pytest.raises(LclValidationError) as duplicate:
        environment.define_type(TypeDeclaration("Task", "namespace"))
    assert duplicate.value.code == "LCL881241"
    with pytest.raises(LclValidationError) as collision:
        environment.define_constant("task", TypeDescriptor("named", name="int"))
    assert collision.value.code == "LCL881241"
    snapshot = environment.freeze()
    assert snapshot.declarations["Task"].kind == "class"
    assert snapshot.declarations["Task"].description == "Template."
    assert snapshot.bindings["task"].kind == "variable"
    assert snapshot.bindings["task"].type.name == "Task"


def test_duplicate_member_in_one_declaration_does_not_register_its_owner() -> None:
    """Conflicting member names in one registration are ambiguous."""
    environment = TypeEnvironment()
    member = MemberSpec("priority", TypeDescriptor("named", name="int"))
    with pytest.raises(LclValidationError) as failure:
        environment.define_class("Task", members=[member, member])
    assert failure.value.code == "LCL881241"
    assert "Task" not in environment.freeze().declarations


def test_inherited_names_accept_one_local_replacement() -> None:
    """Replace an inherited binding and type independently of their original owner."""
    environment = TypeEnvironment()
    environment.define_class("Task", description="Shared template.")
    environment.define_variable("priority", TypeDescriptor("unknown"))
    base = environment.freeze()
    custom = TypeEnvironment(base=base)
    custom.define_class("Task", description="Pricing template.")
    custom.define_variable("priority", TypeDescriptor("named", name="int"))
    with pytest.raises(LclValidationError) as conflict:
        custom.define_variable("priority", TypeDescriptor("named", name="float"))
    assert conflict.value.code == "LCL881241"

    snapshot = custom.freeze()
    assert snapshot.bindings["priority"].type.name == "int"
    assert base.bindings["priority"].type.kind == "unknown"
    assert snapshot.declarations["Task"].description == "Pricing template."
    assert base.declarations["Task"].description == "Shared template."


def test_inherited_dotted_names_allow_siblings_but_block_a_real_parent() -> None:
    """A qualified binding reserves its ancestors for scoped lookup."""
    shared = TypeEnvironment()
    shared.define_variable("service.port", TypeDescriptor("named", name="int"))
    environment = TypeEnvironment(base=shared.freeze())
    environment.define_variable("service.host", TypeDescriptor("named", name="str"))
    with pytest.raises(LclValidationError) as conflict:
        environment.define_variable("service", TypeDescriptor("unknown"))
    assert conflict.value.code == "LCL841221"
    assert set(environment.freeze().bindings) == {"service.port", "service.host"}


def test_replacing_an_inherited_binding_preserves_its_exact_name_mask() -> None:
    """Refining a sensitive input's type cannot silently publish that name."""
    shared = TypeEnvironment()
    shared.define_binding(TypeBinding("service.key", TypeDescriptor("unknown"), masked=True))
    base = shared.freeze()
    environment = TypeEnvironment(base=base)
    text = TypeDescriptor("named", name="str")
    environment.define_variable("service.key", text)
    environment.define_variable("service.key_id", text)

    snapshot = environment.freeze()
    assert snapshot.bindings["service.key"].type == text
    assert snapshot.bindings["service.key"].masked
    assert not snapshot.bindings["service.key_id"].masked
    assert base.bindings["service.key"].type.kind == "unknown"
    assert base.bindings["service.key"].masked


def test_inferred_name_must_belong_to_the_snapshot() -> None:
    """Reject detached registration data that does not identify a declaration."""
    with pytest.raises(LclValidationError) as invalid:
        TypeSnapshot({}, {}, _inferred=frozenset({"not_registered"}))
    assert invalid.value.code == "LCL881251"


def test_nominal_identifier_avoids_metaclass_comparisons_and_hashing() -> None:
    """Use identity even for an unrelated class with a misleading module and name."""

    class Meta(type):
        def __eq__(cls, other: object) -> bool:
            raise AssertionError("Type matching cannot call custom equality.")

        def __hash__(cls) -> int:
            raise AssertionError("Type matching cannot call a custom hash.")

    foreign = Meta("BDCalendar", (), {"__module__": BDCalendar.__module__})
    host = TypeEnvironment()
    host.define_variable("external", foreign)
    host.define_variable("calendar", BDCalendar)
    host.define_variable("unresolved", "BDCalendar")
    snapshot = host.freeze()
    assert snapshot.bindings["external"].type == TypeDescriptor("instance", name="host.BDCalendar")
    assert snapshot.bindings["calendar"].type == TypeDescriptor("instance", name="BDCalendar")
    assert snapshot.bindings["unresolved"].type.kind == "unknown"
    (warning,) = snapshot.diagnostics
    assert warning.code == "LCL155891" and "unresolved" in warning.message


def test_generic_origin_and_class_registration_choose_the_same_identifier() -> None:
    """Bind generic arguments to the host class even when it shares a standard name."""

    class Environment[T]:
        market: T

    host = TypeEnvironment()
    host.define_class(Environment)
    host.define_variable("custom", Environment[str])
    snapshot = host.freeze()
    custom = snapshot.bindings["custom"].type
    assert custom.name == "host.Environment" and custom.args[0].name == "str"
    assert snapshot.declarations["host.Environment"].members[0].name == "market"

"""Host declarations for enums, classes, namespaces and operators."""

import pytest

from lclang.error import LclValidationError
from lclang.lang import SourceName, SourceOrigin, SourcePosition, SourceSpan
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeBinding,
    TypeDeclaration,
    TypeDescriptor,
    TypeEnvironment,
)


def test_enum_members_retain_their_owner_in_a_union_and_list() -> None:
    """Two business enums can both publish SUCCESS without sharing a type."""
    environment = TypeEnvironment()
    state = TypeDescriptor("enum", name="TaskState")
    group = TypeDescriptor("enum", name="StateGroup")
    for owner, descriptor, value in (
        ("TaskState", state, "Success"),
        ("StateGroup", group, "SuccessGroup"),
    ):
        member = MemberSpec("SUCCESS", descriptor, kind="enum_member", public_value=value)
        environment.define_enum(owner, members=[member], description=f"Allowed {owner} values.")

    states = TypeDescriptor("generic", name="list", args=[state])
    allowed = TypeDescriptor("union", args=[state, group, states])
    dependency = TypeDescriptor("instance", name="TaskDependency")
    environment.define_class("TaskDependency")
    signature = CallableSignature([ParameterSpec("required", allowed)], dependency)
    method = TypeDescriptor("callable", signatures=[signature])
    environment.define_class(
        "TaskReference", members=[MemberSpec("require", method, kind="method")]
    )

    snapshot = environment.freeze()
    first = snapshot.declarations["TaskState"].members[0]
    second = snapshot.declarations["StateGroup"].members[0]
    assert first.name == second.name == "SUCCESS"
    assert first.type == state != group
    assert second.type == group
    assert (first.public_value, second.public_value) == ("Success", "SuccessGroup")
    assert snapshot.bindings["StateGroup"].kind == "enum"
    assert snapshot.declarations["TaskState"].description == "Allowed TaskState values."
    require = snapshot.declarations["TaskReference"].members[0].type.signatures[0]
    assert require.return_type == dependency
    arguments = require.parameters[0].type.args
    assert arguments[:2] == (state, group)
    assert arguments[2].name == "list"
    assert arguments[2].args == (state,)


def test_class_declaration_and_exposed_class_are_separate() -> None:
    """A namespace can return an instance before its class is a visible binding."""
    environment = TypeEnvironment()
    reference = TypeDescriptor("instance", name="TaskReference")
    day = ParameterSpec("day", TypeDescriptor("named", name="date"))
    on = TypeDescriptor("callable", signatures=[CallableSignature([day], reference)])
    environment.define_class("TaskReference", members=[MemberSpec("on", on, kind="method")])
    name = ParameterSpec("name", TypeDescriptor("named", name="str"))
    task = TypeDescriptor("callable", signatures=[CallableSignature([name], reference)])
    environment.define_namespace("dep", members=[MemberSpec("task", task, kind="method")])
    environment.define_variable("prices", reference, description="Upstream pricing task.")
    snapshot = environment.freeze()

    assert set(snapshot.bindings) == {"dep", "prices"}
    assert snapshot.bindings["dep"].kind == "namespace"
    assert snapshot.bindings["prices"].description == "Upstream pricing task."
    result = snapshot.declarations["dep"].members[0].type.signatures[0].return_type
    assert result == snapshot.bindings["prices"].type
    assert result.name == "TaskReference"
    recursive = snapshot.declarations[result.name].members[0]
    assert recursive.name == "on"
    assert recursive.type.signatures[0].return_type == result

    constructor = TypeDescriptor("class", name="TaskReference")
    environment.define_binding(TypeBinding("TaskReference", constructor, kind="class"))
    assert environment.freeze().bindings["TaskReference"].type == constructor
    assert "TaskReference" not in snapshot.bindings


def test_operators_keep_their_signatures_and_declaring_type() -> None:
    """Both dependency operators take another dependency and return a dependency."""
    environment = TypeEnvironment()
    environment.define_type(TypeDeclaration("TaskDependency", "class"))
    dependency = TypeDescriptor("instance", name="TaskDependency")
    for operator in ("&", "|"):
        signature = CallableSignature(
            [ParameterSpec("other", dependency)],
            dependency,
            description=f"Combine with {operator}.",
        )
        environment.define_operator("TaskDependency", operator, [signature])

    declaration = environment.freeze().declarations["TaskDependency"]
    operators = {member.name: member for member in declaration.members}
    assert set(operators) == {"&", "|"}
    for symbol, member in operators.items():
        assert member.kind == "operator"
        (overload,) = member.type.signatures
        assert overload.description == f"Combine with {symbol}."
        assert overload.parameters[0].type == overload.return_type == dependency


def test_generic_member_and_masked_binding_preserve_host_locations() -> None:
    """A host can attach source locations without supplying a configuration or value."""
    start = SourcePosition(1, 1, 0)
    span = SourceSpan(SourceOrigin(SourceName("application")), start, SourcePosition(1, 4, 3))
    parameter = TypeDescriptor("typevar", name="T")
    field = MemberSpec("value", parameter, kind="property", span=span)
    environment = TypeEnvironment()
    environment.define_type(
        TypeDeclaration("Box", "class", members=[field], type_parameters=[parameter], span=span)
    )
    boxed = TypeDescriptor("generic", name="Box", args=[TypeDescriptor("unknown")])
    environment.define_binding(TypeBinding("key", boxed, masked=True, span=span))
    snapshot = environment.freeze()
    declaration = snapshot.declarations["Box"]
    binding = snapshot.bindings["key"]

    assert declaration.type_parameters == (parameter,)
    assert declaration.members[0].type == parameter
    assert declaration.span == declaration.members[0].span == binding.span == span
    assert binding.masked
    assert binding.type.args[0].kind == "unknown"


def test_rejected_namespace_keeps_both_registries_unchanged() -> None:
    """A name collision cannot leave a new declaration without its matching binding."""
    environment = TypeEnvironment()
    environment.define_constant("dep", TypeDescriptor("named", name="str"))
    with pytest.raises(LclValidationError) as conflict:
        environment.define_namespace("dep")
    assert conflict.value.code == "LCL881241"
    snapshot = environment.freeze()
    assert "dep" not in snapshot.declarations
    assert snapshot.bindings["dep"].kind == "constant"
    assert snapshot.bindings["dep"].type.name == "str"


def test_same_member_name_cannot_change_the_owning_enum() -> None:
    """Registering a TaskState member as a StateGroup member must fail atomically."""
    environment = TypeEnvironment()
    state = TypeDescriptor("enum", name="TaskState")
    success = MemberSpec("SUCCESS", state, kind="enum_member")
    environment.define_enum("TaskState", members=[success])
    with pytest.raises(LclValidationError) as failure:
        environment.define_enum("StateGroup", members=[success])
    assert failure.value.code == "LCL881251"
    snapshot = environment.freeze()
    assert set(snapshot.declarations) == set(snapshot.bindings) == {"TaskState"}
    assert snapshot.declarations["TaskState"].members[0].type.name == "TaskState"

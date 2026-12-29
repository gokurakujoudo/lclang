"""Host declaration validation at Python API boundaries."""

from collections.abc import Callable
from pathlib import Path
from typing import cast, get_args, get_type_hints

import pytest

from lclang.error import LclValidationError
from lclang.lang import SourceName, SourceOrigin, SourcePosition, SourceSnapshot, SourceSpan
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeBinding,
    TypeDeclaration,
    TypeDescriptor,
    TypeEnvironment,
    TypeSnapshot,
)

TEXT = TypeDescriptor("named", name="str")


def test_enum_class_reference_requires_a_compatible_declaration() -> None:
    """Only a class reference can describe an enum class object."""
    namespace = {"State": TypeDeclaration("State", "namespace")}
    states = {"State": TypeDeclaration("State", "enum")}
    classes = {"cls": TypeBinding("cls", TypeDescriptor("class", name="State"))}
    instances = {"x": TypeBinding("x", TypeDescriptor("instance", name="State"))}
    with pytest.raises(LclValidationError):
        TypeSnapshot(namespace, classes)
    with pytest.raises(LclValidationError):
        TypeSnapshot(states, instances)
    assert TypeSnapshot(states, classes).bindings["cls"].type.kind == "class"


def test_deferred_callable_annotations_resolve_without_a_custom_namespace() -> None:
    """A host can inspect recursive declarations through normal Python type hints."""
    assert get_args(get_type_hints(TypeDescriptor)["signatures"]) == (CallableSignature,)


@pytest.mark.parametrize(
    "construct",
    [
        lambda: TypeDescriptor("invalid"),
        lambda: TypeDescriptor("instance"),
        lambda: TypeDescriptor("none", name="data"),
        lambda: TypeDescriptor("named", name="bad name"),
        lambda: TypeDescriptor("named", name="str", signatures=[CallableSignature([], TEXT)]),
        lambda: TypeDescriptor("generic", name="list"),
        lambda: TypeDescriptor("literal", literals="secret"),
        lambda: TypeDescriptor("literal", literals=[float("inf")]),
        lambda: TypeDescriptor("literal", literals=[float("nan")]),
        lambda: TypeDescriptor("union", args=cast(list[TypeDescriptor], [object()])),
        lambda: TypeDescriptor("union", args=cast(list[TypeDescriptor], "no")),
        lambda: MemberSpec("!", TEXT),
        lambda: MemberSpec("??", TEXT, kind="operator"),
        lambda: MemberSpec("task", TEXT, kind="method"),
        lambda: MemberSpec("status", TEXT, public_value="secret"),
        lambda: MemberSpec("name", TEXT, kind="variable"),
        lambda: TypeBinding("name", TEXT, kind="function"),
        lambda: TypeBinding("name", TEXT, masked=cast(bool, 1)),
        lambda: TypeDeclaration("Task", "callable"),
        lambda: TypeDeclaration("Box", "class", type_parameters=[TEXT]),
        lambda: TypeSnapshot({}, {"wrong": TypeBinding("right", TEXT)}),
        lambda: TypeEnvironment(base=cast(TypeSnapshot, {})),
        lambda: TypeEnvironment().define_member("Missing", MemberSpec("name", TEXT)),
        lambda: TypeEnvironment().define_variable("value", cast(TypeDescriptor, object())),
    ],
)
def test_unsupported_declarations_are_rejected(construct: Callable[[], object]) -> None:
    """Invalid metadata must fail before it can enter an analysis snapshot."""
    with pytest.raises(LclValidationError) as failure:
        construct()
    assert failure.value.code == "LCL881251"
    assert "secret" not in str(failure.value)


@pytest.mark.parametrize(
    "construct",
    [
        lambda: ParameterSpec("bad name", TEXT),
        lambda: ParameterSpec("value", TEXT, kind="keyword"),
        lambda: CallableSignature([], cast(TypeDescriptor, None)),
        lambda: CallableSignature(cast(list[ParameterSpec], [TEXT]), TEXT),
        lambda: TypeEnvironment().define_function(
            "f", signatures=cast(list[CallableSignature], [TEXT])
        ),
    ],
)
def test_invalid_signature_fields(construct: Callable[[], object]) -> None:
    """Validate parameter and result contracts for untyped callers."""
    with pytest.raises(LclValidationError) as failure:
        construct()
    assert failure.value.code == "LCL881271"


def test_snapshot_copies_external_name_tables() -> None:
    """Even independently constructed snapshots have no aliases to the input mappings."""
    data = {"tag": TypeBinding("tag", TEXT)}
    declarations = {"Task": TypeDeclaration("Task", "class")}
    snapshot = TypeSnapshot(declarations, data)
    data.clear()
    declarations.clear()
    assert snapshot.bindings["tag"].type == TEXT
    assert snapshot.declarations["Task"].kind == "class"


def test_declaration_locations_never_retain_mutable_host_data_or_source_text() -> None:
    """A span can navigate to a host declaration without keeping private content."""

    class HostName(str):
        user_object: object

    name = HostName("app")
    name.user_object = object()
    start = SourcePosition(1, 1, 0)
    origin = SourceOrigin(SourceName("app"), Path("app.py"))
    span = SourceSpan(origin, start, start, snapshot=SourceSnapshot("secret", start))
    field = MemberSpec("field", TEXT, span=span)
    assert field.span is not None and field.span == span and field.span.snapshot is None
    bad_name = SourceOrigin(SourceName(cast(str, ["app"])))
    extra = SourceOrigin(SourceName(name))
    bad_path = SourceOrigin(SourceName("app"), cast(Path, object()))
    for create in (
        lambda: TypeDeclaration("T", "class", span=SourceSpan(bad_name, start, start)),
        lambda: TypeBinding("v", TEXT, span=SourceSpan(extra, start, start)),
        lambda: MemberSpec("field", TEXT, span=SourceSpan(bad_path, start, start)),
    ):
        with pytest.raises(LclValidationError) as failure:
            create()
        assert failure.value.code == "LCL881251"


def test_freezing_checks_nested_forward_references_and_inherited_kinds() -> None:
    """Resolve named targets once both tables are complete, even in signatures."""
    env = TypeEnvironment()
    env.define_enum("State")
    shadow = TypeEnvironment(base=env.freeze())
    shadow.define_class("State")
    with pytest.raises(LclValidationError) as failure:
        shadow.freeze()
    assert failure.value.code == "LCL881251"
    task = TypeDescriptor("instance", name="Task")
    group = TypeDescriptor("generic", name="list", args=[task])
    signature = CallableSignature([ParameterSpec("items", group)], TEXT)
    method = TypeDescriptor("callable", signatures=[signature])
    env.define_namespace("dep", members=[MemberSpec("names", method, kind="method")])
    with pytest.raises(LclValidationError) as failure:
        env.freeze()
    assert failure.value.code == "LCL881251"
    env.define_class("Task")
    assert env.freeze().declarations["dep"].members[0].type == method
    missing = TypeDescriptor("callable", signatures=[CallableSignature([], task)])
    with pytest.raises(LclValidationError) as failure:
        TypeSnapshot({}, {"factory": TypeBinding("factory", missing)})
    assert failure.value.code == "LCL881251"

"""Host declaration validation at Python API boundaries."""

from collections.abc import Callable
from typing import cast, get_args, get_type_hints

import pytest

from lclang.error import LclValidationError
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

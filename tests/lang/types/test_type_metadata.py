"""Versioned, detached editor metadata from frozen host declarations."""

import json
from pathlib import Path
from typing import cast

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
    export_type_metadata,
)


def test_empty_catalog_and_stable_name_order() -> None:
    """Registration order does not affect JSON object order."""
    env = TypeEnvironment()
    assert export_type_metadata(env.freeze()) == {
        "schema_version": 1,
        "declarations": {},
        "bindings": {},
    }
    env.define_namespace("zeta")
    env.define_namespace("alpha")
    other = TypeEnvironment()
    other.define_namespace("alpha")
    other.define_namespace("zeta")
    snapshot = env.freeze()
    first = export_type_metadata(snapshot)
    assert type(first["schema_version"]) is int
    assert list(first) == ["schema_version", "declarations", "bindings"]
    for field in ("declarations", "bindings"):
        assert list(cast(dict[str, object], first[field])) == ["alpha", "zeta"]
    assert json.dumps(first) == json.dumps(export_type_metadata(other.freeze()))
    cast(dict[str, object], first["declarations"]).clear()
    assert export_type_metadata(snapshot) == export_type_metadata(other.freeze())


def test_recursive_class_keeps_overloads_and_argument_help_in_order() -> None:
    """Nested generic arguments and recursive returns share stable reference names."""
    env = TypeEnvironment()
    task = TypeDescriptor("instance", name="Task")
    parameter = TypeDescriptor("typevar", name="T")
    batch = TypeDescriptor("generic", name="list", args=[task])
    optional = TypeDescriptor("union", args=[batch, TypeDescriptor("none")])
    jobs = ParameterSpec("jobs", optional, kind="keyword_only", description="Input tasks.")
    flags = TypeDescriptor("literal", literals=["UK", False, 0, 1.5, None])
    region = ParameterSpec("region", flags, kind="keyword_only", required=False)
    single = CallableSignature([], task, description="Current task.")
    many = CallableSignature([jobs, region], batch, return_description="Parent tasks.")
    method = TypeDescriptor("callable", signatures=[single, many])
    env.define_type(
        TypeDeclaration(
            "Task",
            "class",
            type_parameters=[parameter],
            members=[MemberSpec("parent", method, kind="method", description="Find parents.")],
            description="Scheduled task.",
        )
    )
    env.define_variable("prices", task, description="Price feed.")
    data = export_type_metadata(env.freeze())
    assert json.loads(json.dumps(data, allow_nan=False)) == data
    reference = {"kind": "instance", "name": "Task"}
    assert data["bindings"] == {
        "prices": {"kind": "variable", "description": "Price feed.", "type": reference}
    }
    group = {"kind": "generic", "name": "list", "args": [reference]}
    signatures: list[dict[str, object]] = [
        {
            "parameters": [],
            "return_type": reference,
            "description": "Current task.",
            "return_description": "",
        },
        {
            "parameters": [
                {
                    "name": "jobs",
                    "kind": "keyword_only",
                    "required": True,
                    "description": "Input tasks.",
                    "type": {"kind": "union", "args": [group, {"kind": "none"}]},
                },
                {
                    "name": "region",
                    "kind": "keyword_only",
                    "required": False,
                    "description": "",
                    "type": {"kind": "literal", "literals": ["UK", False, 0, 1.5, None]},
                },
            ],
            "return_type": group,
            "description": "",
            "return_description": "Parent tasks.",
        },
    ]
    assert data["declarations"] == {
        "Task": {
            "kind": "class",
            "description": "Scheduled task.",
            "type_parameters": [{"kind": "typevar", "name": "T"}],
            "members": [
                {
                    "name": "parent",
                    "kind": "method",
                    "description": "Find parents.",
                    "type": {"kind": "callable", "signatures": signatures},
                }
            ],
        }
    }


def test_enum_members_retain_explicit_values_and_distinct_owners() -> None:
    """Unpublished values stay absent, including beside false or zero values."""
    env = TypeEnvironment()
    for name, value in (("State", False), ("Group", 0)):
        owner = TypeDescriptor("enum", name=name)
        env.define_enum(
            name,
            members=[
                MemberSpec("SUCCESS", owner, kind="enum_member", public_value=value),
                MemberSpec("FAILURE", owner, kind="enum_member"),
            ],
        )
    result = json.loads(json.dumps(export_type_metadata(env.freeze()), allow_nan=False))
    for name, value in (("State", False), ("Group", 0)):
        first, second = result["declarations"][name]["members"]
        assert first["name"] == "SUCCESS"
        assert first["type"] == second["type"] == {"kind": "enum", "name": name}
        assert type(first["value"]) is type(value) and first["value"] == value
        assert second["name"] == "FAILURE" and "value" not in second


def test_masked_enum_never_exports_its_private_members_or_values() -> None:
    """A hidden enum's declarations and public-value fields stay out of the catalog."""
    env = TypeEnvironment()
    state = TypeDescriptor("enum", name="Internal")
    member = MemberSpec("HIDDEN", state, kind="enum_member", public_value="secret")
    env.define_enum("Internal", members=[member])
    child = TypeEnvironment(base=env.freeze())
    child.define_binding(TypeBinding("Internal", state, kind="enum", masked=True))
    assert export_type_metadata(child.freeze()) == {
        "schema_version": 1,
        "declarations": {},
        "bindings": {},
    }


def test_masks_hide_private_references_but_keep_shared_and_independent_types() -> None:
    """Follow parameter and result references through a private type cycle."""
    env = TypeEnvironment()
    private = TypeDescriptor("instance", name="Private")
    shared = TypeDescriptor("instance", name="Shared")
    nested = TypeDescriptor("instance", name="Nested")
    env.define_class("Private", members=[MemberSpec("nested", nested)])
    env.define_class("Nested", members=[MemberSpec("parent", private)])
    env.define_class("Shared")
    env.define_class("Standalone")
    env.define_class("Payload", description="secret")
    arg = ParameterSpec("key", TypeDescriptor("generic", name="Payload", args=[private]))
    signature = CallableSignature([arg], shared, description="credential")
    hidden = TypeDescriptor("callable", signatures=[signature])
    env.define_binding(TypeBinding("service.key", hidden, masked=True, description="token"))
    env.define_variable("service.status", shared)
    child = TypeEnvironment(base=env.freeze())
    child.define_function("service.key", signatures=[signature])
    encoded = json.dumps(export_type_metadata(child.freeze()), allow_nan=False)
    data = json.loads(encoded)
    assert list(data["bindings"]) == ["service.status"]
    assert list(data["declarations"]) == ["Shared", "Standalone"]
    for word in ("service.key", "credential", "token", "secret", "Private", "Nested", "Payload"):
        assert word not in encoded


def test_public_members_retain_shared_references_without_source_or_default_values() -> None:
    """A public standalone declaration can reuse a type behind a masked name."""
    origin = SourceOrigin(SourceName("private.py"), Path("internal") / "private.py")
    position = SourcePosition(1, 1, 0)
    span = SourceSpan(origin, position, position, snapshot=SourceSnapshot("sensitive", position))
    env = TypeEnvironment()
    item = TypeDescriptor("instance", name="Result")
    env.define_class("Result")
    env.define_binding(TypeBinding("password", item, masked=True))
    field = MemberSpec("result", item, span=span)
    env.define_type(TypeDeclaration("Response", "class", members=[field], span=span))
    env.define_binding(TypeBinding("message", TypeDescriptor("unknown"), span=span))
    encoded = json.dumps(export_type_metadata(env.freeze()))
    assert list(json.loads(encoded)["declarations"]) == ["Response", "Result"]
    for word in ("private.py", "internal", "sensitive", "password", "span", "default", "masked"):
        assert word not in encoded


def test_export_rejects_a_runtime_object_without_inspection_or_string_conversion() -> None:
    """Runtime attributes and object representations must stay outside the export."""

    class Runtime:
        @property
        def bindings(self) -> object:
            raise AssertionError("read a credential")

        def __repr__(self) -> str:
            raise AssertionError("rendered a credential")

        def __str__(self) -> str:
            raise AssertionError("converted a credential")

    with pytest.raises(LclValidationError) as invalid:
        export_type_metadata(cast(TypeSnapshot, Runtime()))
    assert invalid.value.code == "LCL881251"
    assert "credential" not in str(invalid.value)

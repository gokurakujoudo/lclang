"""Callable overloads, parameter rules and manual type descriptors."""

from typing import cast

import pytest

from lclang.error import LclValidationError
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
)


def test_overloads_keep_order_and_detach_every_input_list() -> None:
    """The host can reuse its mutable input lists after publishing the signatures."""
    environment = TypeEnvironment()
    day = TypeDescriptor("named", name="date")
    parameters = [ParameterSpec("day", day, kind="positional_only", description="Business day.")]
    single = CallableSignature(parameters, day, return_description="Adjusted business date.")
    element_types = [day]
    days = TypeDescriptor("generic", name="list", args=element_types)
    batch = CallableSignature([ParameterSpec("days", days)], days, description="Adjust all dates.")
    overloads = [single, batch]
    environment.define_function("adjust", signatures=overloads, description="Move to a workday.")
    snapshot = environment.freeze()
    parameters.clear()
    element_types.clear()
    overloads.reverse()

    binding = snapshot.bindings["adjust"]
    assert binding.kind == "function"
    assert binding.description == "Move to a workday."
    assert binding.type.kind == "callable"
    first, second = binding.type.signatures
    assert first.parameters[0].name == "day"
    assert first.parameters[0].description == "Business day."
    assert first.parameters[0].kind == "positional_only"
    assert first.return_type == day
    assert first.return_description == "Adjusted business date."
    assert second.description == "Adjust all dates."
    assert second.parameters[0].name == "days"
    assert second.return_type.name == "list"
    assert second.return_type.args == (day,)


def test_omission_and_nullable_arguments_are_independent() -> None:
    """A required argument may accept None and a defaulted argument may exclude it."""
    text = TypeDescriptor("named", name="str")
    optional_text = TypeDescriptor("union", args=[text, TypeDescriptor("none")])
    signature = CallableSignature(
        [
            ParameterSpec("name", optional_text, kind="positional_only"),
            ParameterSpec("mode", text, required=False),
            ParameterSpec("values", text, kind="var_positional"),
            ParameterSpec("target", text, kind="keyword_only"),
            ParameterSpec("options", text, kind="var_keyword"),
        ],
        TypeDescriptor("self"),
    )
    assert [(p.kind, p.required) for p in signature.parameters] == [
        ("positional_only", True),
        ("positional_or_keyword", False),
        ("var_positional", False),
        ("keyword_only", True),
        ("var_keyword", False),
    ]
    assert signature.parameters[0].type.args[1].kind == "none"
    assert signature.parameters[1].type == text
    assert signature.return_type.kind == "self"


def test_literal_types_preserve_scalar_identity() -> None:
    """Numeric equality in Python cannot collapse three distinct literal types."""
    assert (
        len(
            {
                TypeDescriptor("literal", literals=[True]),
                TypeDescriptor("literal", literals=[1]),
                TypeDescriptor("literal", literals=[1.0]),
            }
        )
        == 3
    )
    choices = ["London", "Tokyo"]
    cities = TypeDescriptor("literal", literals=choices)
    choices.clear()
    assert cities.literals == ("London", "Tokyo")


@pytest.mark.parametrize(
    "kinds",
    [
        ("keyword_only", "positional_only"),
        ("positional_or_keyword", "positional_only"),
        ("var_positional", "var_positional"),
        ("var_keyword", "var_keyword"),
        ("var_keyword", "keyword_only"),
    ],
)
def test_incompatible_parameter_kinds_are_invalid_signatures(kinds: tuple[str, str]) -> None:
    """Reject out-of-order parameter groups and duplicate variadic groups."""
    text = TypeDescriptor("named", name="str")
    first = ParameterSpec("first", text, kind=kinds[0])
    second = ParameterSpec("second", text, kind=kinds[1])
    with pytest.raises(LclValidationError) as failure:
        CallableSignature([first, second], text)
    assert failure.value.code == "LCL881271"


def test_duplicate_and_required_after_optional_parameters_fail() -> None:
    """Ambiguous positional calls must fail at declaration time."""
    text = TypeDescriptor("named", name="str")
    required = ParameterSpec("name", text)
    optional = ParameterSpec("market", text, required=False)
    with pytest.raises(LclValidationError) as duplicate:
        CallableSignature([required, required], text)
    assert duplicate.value.code == "LCL881271"
    with pytest.raises(LclValidationError) as misplaced:
        CallableSignature([optional, required], text)
    assert misplaced.value.code == "LCL881271"


def test_descriptors_cannot_retain_opaque_business_objects() -> None:
    """Untyped callers cannot leak a host object through a public scalar field."""
    value = cast(str, object())
    state = TypeDescriptor("enum", name="TaskState")
    with pytest.raises(LclValidationError) as literal:
        TypeDescriptor("literal", literals=[value])
    assert literal.value.code == "LCL881251"
    with pytest.raises(LclValidationError) as member:
        MemberSpec("SUCCESS", state, kind="enum_member", public_value=value)
    assert member.value.code == "LCL881251"


def test_callable_must_declare_at_least_one_signature() -> None:
    """A function with no arguments still needs an explicit return type."""
    with pytest.raises(LclValidationError) as failure:
        TypeDescriptor("callable")
    assert failure.value.code == "LCL881271"
    declaration = TypeDescriptor(
        "callable", signatures=[CallableSignature([], TypeDescriptor("none"))]
    )
    assert declaration.signatures[0].parameters == ()
    assert declaration.signatures[0].return_type.kind == "none"

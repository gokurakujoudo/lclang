"""JSON metadata for editors using frozen host declarations.

Defines ``TYPE_METADATA_SCHEMA_VERSION``, ``export_type_metadata``, ``find_referenced_types``,
``export_type_descriptor``, ``export_signature``, ``export_member`` and ``export_declaration``.
"""

from lclang.error import DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_failure
from lclang.lang.types.callable_signature import CallableSignature
from lclang.lang.types.declaration_validation import require_declaration
from lclang.lang.types.type_declaration import MemberSpec, TypeDeclaration, iter_member_types
from lclang.lang.types.type_descriptor import TypeDescriptor
from lclang.lang.types.type_snapshot import TypeSnapshot

# This unitless integer identifies the first public editor format in the host type
# reference. It changes independently of the package version so readers can check it.
TYPE_METADATA_SCHEMA_VERSION = 1


def export_type_descriptor(descriptor: TypeDescriptor) -> dict[str, object]:
    """Encode inline types and refer to declarations by name.

    :param descriptor: Validated host type.
    :returns: A fresh JSON object containing the fields for this type's kind.
    """
    result: dict[str, object] = {"kind": descriptor.kind}
    if descriptor.name is not None:
        result["name"] = descriptor.name
    if descriptor.args:
        result["args"] = [export_type_descriptor(arg) for arg in descriptor.args]
    if descriptor.literals:
        result["literals"] = list(descriptor.literals)
    if descriptor.signatures:
        result["signatures"] = [export_signature(s) for s in descriptor.signatures]
    return result


def export_signature(signature: CallableSignature) -> dict[str, object]:
    """Describe an overload in call order without parameter default values.

    :param signature: Call contract with its LCL return type.
    :returns: Parameter and result metadata for one overload.
    """
    return {
        "parameters": [
            {
                "name": parameter.name,
                "kind": parameter.kind,
                "type": export_type_descriptor(parameter.type),
                "required": parameter.required,
                "description": parameter.description,
            }
            for parameter in signature.parameters
        ],
        "return_type": export_type_descriptor(signature.return_type),
        "description": signature.description,
        "return_description": signature.return_description,
    }


def export_member(member: MemberSpec) -> dict[str, object]:
    """Include an enum value only when the host explicitly publishes it.

    :param member: Member of a visible declaration.
    :returns: Public member data without its source location.
    """
    result: dict[str, object] = {
        "name": member.name,
        "kind": member.kind,
        "type": export_type_descriptor(member.type),
        "description": member.description,
    }
    if member.public_value is not None:
        result["value"] = member.public_value
    return result


def export_declaration(declaration: TypeDeclaration) -> dict[str, object]:
    """Encode one type in its original parameter and member order.

    :param declaration: Named type in the public catalog.
    :returns: Public information for the declaration's name.
    """
    return {
        "kind": declaration.kind,
        "description": declaration.description,
        "type_parameters": [export_type_descriptor(t) for t in declaration.type_parameters],
        "members": [export_member(member) for member in declaration.members],
    }


def find_referenced_types(
    snapshot: TypeSnapshot, bindings: set[str], declarations: set[str], *, include_receivers: bool
) -> set[str]:
    """Follow references from a group of names without revisiting recursive types.

    :param snapshot: Complete host catalog.
    :param bindings: Binding names to start from.
    :param declarations: Additional declaration names to include as roots.
    :param include_receivers: Follow hidden parameters only when tracing private types.
    :returns: All declarations reachable from these roots, including the roots.
    """
    reached = set(declarations)
    pending = [snapshot.bindings[name].type for name in bindings]
    for root in declarations:
        pending.extend(
            iter_member_types(snapshot.declarations[root], include_receivers=include_receivers)
        )
    seen: set[int] = set()
    while pending:
        item = pending.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        name = item.name
        if (
            name is not None
            and item.kind != "typevar"
            and name not in reached
            and name in snapshot.declarations
        ):
            reached.add(name)
            pending.extend(
                iter_member_types(snapshot.declarations[name], include_receivers=include_receivers)
            )
        pending.extend(item.args)
        for signature in item.signatures:
            pending.append(signature.return_type)
            pending.extend(parameter.type for parameter in signature.parameters)
    return reached


@guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
def export_type_metadata(snapshot: TypeSnapshot) -> dict[str, object]:
    """Export a frozen catalog for an editor without reading runtime values.

    Exclude masked names and types used only by them. Retain types shared with
    public bindings or independently declared types. Keys in both tables follow
    Unicode name order.

    :param snapshot: Frozen host declarations and bindings.
    :returns: Detached JSON data with a schema version and two name tables.
    :raises LclValidationError: If *snapshot* is not a type snapshot.
    """
    require_declaration(type(snapshot) is TypeSnapshot, "expected a type snapshot")
    masked = {name for name, binding in snapshot.bindings.items() if binding.masked}
    public = set(snapshot.bindings) - masked
    declared = set(snapshot.declarations)
    private_types = find_referenced_types(
        snapshot, masked, declared & masked, include_receivers=True
    )
    visible_types = find_referenced_types(
        snapshot, public, declared - private_types, include_receivers=False
    )
    return {
        "schema_version": TYPE_METADATA_SCHEMA_VERSION,
        "declarations": {
            name: export_declaration(snapshot.declarations[name]) for name in sorted(visible_types)
        },
        "bindings": {
            name: {
                "kind": snapshot.bindings[name].kind,
                "description": snapshot.bindings[name].description,
                "type": export_type_descriptor(snapshot.bindings[name].type),
            }
            for name in sorted(public)
        },
    }

"""Resolve public members and bind type parameters without touching host values.

Defines ``expand_literals``, ``substitute_signature``, ``substitute_type``,
``resolve_member``.
"""

from collections.abc import Mapping
from dataclasses import replace

from lclang.lang.analysis.type_compatibility import (
    NONE,
    UNKNOWN,
    get_alternatives,
    make_named,
    make_union,
)
from lclang.lang.types import CallableSignature, MemberSpec, TypeDeclaration, TypeDescriptor


def expand_literals(value: TypeDescriptor) -> tuple[TypeDescriptor, ...]:
    """Use the scalar type of each literal alternative for operator dispatch.

    :param value: Declared argument or operand.
    :returns: Flat alternatives with literal choices widened to their scalar types.
    """
    return tuple(
        scalar
        for item in get_alternatives(value)
        for scalar in (
            tuple(NONE if v is None else make_named(type(v).__name__) for v in item.literals)
            if item.kind == "literal"
            else (item,)
        )
    )


def substitute_signature(
    signature: CallableSignature,
    mapping: Mapping[str, TypeDescriptor],
    receiver: TypeDescriptor | None = None,
) -> CallableSignature:
    """Specialize an entire signature including nested callbacks.

    :param signature: Declared overload.
    :param mapping: Inferred type arguments keyed by parameter name.
    :param receiver: Actual type for Self.
    :returns: A detached signature with descriptions and parameter modes intact.
    """
    return replace(
        signature,
        parameters=tuple(
            replace(p, type=substitute_type(p.type, mapping, receiver))
            for p in signature.parameters
        ),
        return_type=substitute_type(signature.return_type, mapping, receiver),
    )


def substitute_type(
    value: TypeDescriptor,
    mapping: Mapping[str, TypeDescriptor],
    receiver: TypeDescriptor | None = None,
) -> TypeDescriptor:
    """Substitute known parameters once, leaving free type variables available.

    :param value: Type to specialize.
    :param mapping: Bound parameters.
    :param receiver: Concrete instance when specializing a member.
    :returns: The specialized descriptor.
    """
    if value.kind == "self":
        return receiver or value
    if value.kind == "typevar":
        return mapping.get(str(value.name), value)
    if value.args:
        args = tuple(substitute_type(arg, mapping, receiver) for arg in value.args)
        return make_union(args) if value.kind == "union" else replace(value, args=args)
    if value.signatures:
        return replace(
            value,
            signatures=tuple(substitute_signature(s, mapping, receiver) for s in value.signatures),
        )
    return value


def resolve_member(
    receiver: TypeDescriptor, name: str, declarations: Mapping[str, TypeDeclaration]
) -> tuple[TypeDescriptor | None, MemberSpec | None]:
    """Look up a member using only declared metadata and generic arguments.

    :param receiver: One possible receiver type.
    :param name: Exact member spelling.
    :param declarations: Type catalog for the document.
    :returns: Specialized type and optional member record. A missing type indicates
        a definite error. A declaration with no class members is opaque.
    """
    if receiver.kind == "none":
        return None, None
    declaration = declarations.get(str(receiver.name)) if receiver.name else None
    if declaration is None:
        return UNKNOWN, None
    member = next((m for m in declaration.members if m.name == name), None)
    if member is None:
        if receiver.name == "Environment" and receiver.kind == "generic":
            return receiver.args[0], None
        if not declaration.members and declaration.kind == "class":
            return UNKNOWN, None
        return None, None
    bound = {
        str(variable.name): actual
        for variable, actual in zip(declaration.type_parameters, receiver.args, strict=False)
    }
    target = replace(receiver, kind="instance") if receiver.kind == "class" else receiver
    return substitute_type(member.type, bound, target), member

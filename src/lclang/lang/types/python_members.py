"""Read public class declarations without binding descriptors to instances.

Defines ``read_declaration``, ``read_members``, ``read_method`` and ``OPERATORS``.
"""

from collections.abc import Callable, Sequence
from enum import Enum
from inspect import getattr_static
from types import FunctionType
from typing import Any, cast

from lclang.lang.types.declaration_validation import (
    freeze_sequence,
    require_declaration,
    validate_unique_names,
)
from lclang.lang.types.python_annotations import AnnotationReader, read_hints
from lclang.lang.types.python_signatures import read_function
from lclang.lang.types.type_declaration import MemberSpec, TypeDeclaration, make_instance_method
from lclang.lang.types.type_descriptor import TypeDescriptor

# The unitless Python data model names map to the LCL operators that dispatch to them.
# Positive and negative share their spelling with binary addition and subtraction.
OPERATORS = {
    "__and__": "&",
    "__or__": "|",
    "__xor__": "^",
    "__invert__": "~",
    "__add__": "+",
    "__sub__": "-",
    "__pos__": "+",
    "__neg__": "-",
    "__mul__": "*",
    "__matmul__": "@",
    "__truediv__": "/",
    "__floordiv__": "//",
    "__mod__": "%",
    "__pow__": "**",
    "__lshift__": "<<",
    "__rshift__": ">>",
    "__lt__": "<",
    "__le__": "<=",
    "__gt__": ">",
    "__ge__": ">=",
    "__eq__": "==",
    "__ne__": "!=",
}


def read_declaration(
    reader: AnnotationReader,
    name: str,
    kind: str,
    cls: type | None,
    members: Sequence[MemberSpec],
    description: str,
) -> TypeDeclaration:
    """Merge explicit member overrides with declarations from a trusted class.

    :param reader: Collector for this registration.
    :param name: Stable declaration name.
    :param kind: Class, enum or namespace.
    :param cls: Trusted class, if one was supplied.
    :param members: Manually declared members, which take precedence.
    :param description: Public help text.
    :returns: Standalone declaration with no live class.
    :raises LclValidationError: If registration inputs are invalid.
    """
    overrides = freeze_sequence(members, MemberSpec)
    validate_unique_names(m.name for m in overrides)
    fields: dict[str, MemberSpec] = {}
    parameters: tuple[TypeDescriptor, ...] = ()
    if cls is not None:
        require_declaration(issubclass(type(cls), type), "expected a Python class")
        if kind == "enum":
            require_declaration(issubclass(cls, Enum), "expected a Python enum class")
            member_names: dict[str, Enum] = getattr_static(cls, "_member_map_")
            target = TypeDescriptor("enum", name=name)
            fields.update((n, MemberSpec(n, target, kind="enum_member")) for n in member_names)
        else:
            fields = read_members(reader, cls, {m.name for m in overrides}, kind == "class")
            variables: tuple[object, ...] = getattr_static(type, "__type_params__").__get__(
                cls
            ) or getattr_static(cls, "__parameters__", ())
            if type(variables) is tuple:
                parameters = tuple(reader.read_type(v) for v in variables)
    fields.update((member.name, member) for member in overrides)
    return TypeDeclaration(
        name,
        kind,
        members=tuple(fields.values()),
        type_parameters=parameters,
        description=description,
    )


def read_members(
    reader: AnnotationReader, cls: type, skip: set[str], expose_class: bool
) -> dict[str, MemberSpec]:
    """Read declared attributes and unbound methods in inheritance order.

    :param reader: Collector for this registration.
    :param cls: Trusted Python class.
    :param skip: Names with hand-written replacements.
    :param expose_class: Whether the host declares a class with unbound methods.
    :returns: Member records keyed by their LCL names.
    """
    bases: tuple[type, ...] = tuple(reversed(getattr_static(type, "__mro__").__get__(cls)[:-1]))
    if any(
        getattr_static(type(base), key) is not getattr_static(type, key)
        for base in bases
        for key in ("__dict__", "__bases__")
    ):
        # type.__dir__ consults both attributes while walking the hierarchy.
        reader.incomplete = True
        return {}
    annotations: dict[str, Any] = {}
    for base in bases:
        annotations.update(read_hints(reader, base, base))
    fields: dict[str, MemberSpec] = {}
    for label, hint in annotations.items():
        if not label.startswith("_") and label not in skip:
            member = AnnotationReader(reader.references, reader.classes)
            fields[label] = MemberSpec(label, member.read_type(hint))
            if member.incomplete:
                reader.missing_members.add(label)
    for key in type.__dir__(cls):
        name = OPERATORS.get(key, key)
        if name.startswith("_") or name in skip:
            continue
        value: object = getattr_static(cls, key)
        member = AnnotationReader(reader.references, reader.classes)
        if type(value) is property:
            result = (
                read_hints(member, value.fget, cls).get("return", object())
                if type(value.fget) is FunctionType
                else object()
            )
            fields[name] = MemberSpec(name, member.read_type(result, result=True), kind="property")
        elif type(value) in (FunctionType, staticmethod, classmethod):
            method = read_method(member, cls, name, value, key in OPERATORS, expose_class)
            if method.kind == "operator" and name in fields:
                previous = fields[name].type.signatures
                combined = TypeDescriptor(
                    "callable", signatures=(*previous, *method.type.signatures)
                )
                method = MemberSpec(name, combined, kind="operator")
            fields[name] = method
        else:
            continue
        if key not in OPERATORS:
            reader.missing_members.discard(name)
        if member.incomplete:
            reader.missing_members.add(name)
    return fields


def read_method(
    reader: AnnotationReader,
    cls: type,
    name: str,
    value: Any,
    operator: bool,
    expose_class: bool,
) -> MemberSpec:
    """Retain an explicit receiver only for ordinary methods on a class.

    :param reader: Collector for this registration.
    :param cls: Class containing the method.
    :param name: Public member or operator spelling.
    :param value: Static class dictionary entry.
    :param operator: Whether the name is a supported operator.
    :param expose_class: Whether class access can leave the receiver unbound.
    :returns: One member with detached overloads.
    """
    kind = "method"
    if isinstance(value, (staticmethod, classmethod)):
        kind = "staticmethod" if isinstance(value, staticmethod) else "classmethod"
        value = cast(Any, value).__func__
    function = cast(Callable[..., object], value)
    if expose_class and kind == "method" and not operator:
        method, summary = read_function(reader, function, owner=cls, mode="unbound")
        return make_instance_method(name, method, summary)
    method, summary = read_function(
        reader, function, owner=cls, mode="plain" if kind == "staticmethod" else "bound"
    )
    return MemberSpec(name, method, kind="operator" if operator else kind, description=summary)

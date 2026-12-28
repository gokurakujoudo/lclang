"""Translate trusted Python annotations into detached host type descriptors.

Defines ``AnnotationReader``, ``read_hints``, ``read_class_name``, ``has_forward_hint``
and ``is_annotation``.
"""

from annotationlib import Format, ForwardRef
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from enum import Enum
from inspect import Signature, getattr_static
from typing import (
    Annotated,
    Any,
    ClassVar,
    Final,
    Literal,
    Self,
    TypeVar,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
)

from lclang.error.native_wrap import is_ordinary_failure
from lclang.lang.types.callable_signature import CallableSignature, ParameterSpec
from lclang.lang.types.declaration_validation import Scalar
from lclang.lang.types.type_declaration import TypeDeclaration
from lclang.lang.types.type_descriptor import TypeDescriptor


def read_class_name(cls: type) -> str:
    """Bypass any replacement name property on a host metaclass.

    :param cls: Class whose declared name identifies the type.
    :returns: The name stored by Python itself.
    """
    return cast(str, type.__dict__["__name__"].__get__(cls))


def read_hints(
    reader: AnnotationReader, target: object, owner: type | None = None
) -> dict[str, Any]:
    """Resolve annotations only during explicit registration of a trusted object.

    :param reader: Collector for unavailable hints.
    :param target: Function, method or class supplied by the host.
    :param owner: Class available for local recursive references.
    :returns: Hints including unresolved forward references, or an empty map on failure.
    """
    localns = {read_class_name(owner): owner} if owner is not None else None
    if issubclass(type(target), type) and any(
        type(getattr_static(type(target), key, None)) is property
        for key in ("__type_params__", "__annotations__", "__module__", "__mro__", "__dict__")
    ):
        reader.incomplete = True
        return {}
    try:
        return get_type_hints(target, localns=localns, format=Format.FORWARDREF)
    except Exception as error:
        if not is_ordinary_failure(error):
            raise
        reader.incomplete = True
        return {}


def is_annotation(value: object) -> bool:
    """Recognize host annotation inputs without accepting arbitrary instances.

    :param value: Candidate annotation.
    :returns: Whether it is a type or typing construct accepted for registration.
    """
    return (
        value is None
        or value is Self
        or issubclass(type(value), type)
        or type(value) in (TypeVar, ForwardRef, str)
        or type.__dict__["__module__"].__get__(type(value))
        in ("typing", "types", "collections.abc")
        and get_origin(value) is not None
    )


def has_forward_hint(value: object) -> bool:
    """Detect postponed hints without inspecting a host class or instance.

    :param value: One annotation or a list of Callable parameters.
    :returns: Whether a nested reference requires Python's hint resolution.
    """
    if type(value) is list:
        return any(has_forward_hint(v) for v in cast(list[object], value))
    if type(value) in (str, ForwardRef):
        return True
    if issubclass(type(value), type) or not is_annotation(value):
        return False
    return any(has_forward_hint(v) for v in get_args(value))


@dataclass(slots=True)
class AnnotationReader:
    """Collect nominal references and missing hints for one registration.

    :param references: Opaque declarations filled in by explicit registration.
    :param incomplete: Whether a supported annotation was unavailable.
    :param receiver: Actual owner of a separately registered bound method.
    """

    references: dict[str, TypeDeclaration] = field(default_factory=dict[str, TypeDeclaration])
    incomplete: bool = False
    receiver: type | None = None

    def mark_unknown(self) -> TypeDescriptor:
        """Mark a gap without saving the annotation, exception or default value.

        :returns: An unknown type for the affected position.
        """
        self.incomplete = True
        return TypeDescriptor("unknown")

    def read_type(self, annotation: object, *, result: bool = False) -> TypeDescriptor:
        """Convert one annotation and its arguments without materializing a value.

        :param annotation: Resolved Python annotation or an explicit descriptor.
        :param result: Whether LCL automatically awaits this result.
        :returns: The corresponding type, with unknowns for unsupported shapes.
        """
        if type(annotation) is TypeDescriptor:
            return annotation
        if annotation is None or annotation is type(None):
            return TypeDescriptor("none")
        if annotation is Self:
            if self.receiver is not None:
                return self.read_class(self.receiver)
            return TypeDescriptor("self")
        if annotation is Ellipsis:
            return TypeDescriptor("named", name="Ellipsis")
        if annotation is Signature.empty or annotation is Any:
            return self.mark_unknown()
        if issubclass(type(annotation), type):
            return self.read_class(cast(type, annotation))
        if type(annotation) is TypeVar:
            return TypeDescriptor("typevar", name=annotation.__name__)
        origin = get_origin(annotation)
        args = get_args(annotation)
        if origin in (Annotated, ClassVar, Final):
            return self.read_type(args[0], result=result)
        if result and origin in (Awaitable, Coroutine) and args:
            return self.read_type(args[-1], result=True)
        if origin is Union:
            return TypeDescriptor(
                "union", args=tuple(self.read_type(a, result=result) for a in args)
            )
        if origin is Literal:
            if all(type(v) in (str, int, bool, float, type(None)) for v in args):
                return TypeDescriptor("literal", literals=cast(tuple[Scalar, ...], args))
            return self.mark_unknown()
        if origin is Callable and args:
            return self.read_callable(args[0], args[1])
        if origin is type and args and isinstance(args[0], type):
            return self.read_class(args[0], as_class=True)
        if isinstance(origin, type) and args:
            return TypeDescriptor(
                "generic",
                name=read_class_name(cast(Any, origin)),
                args=tuple(self.read_type(a) for a in args),
            )
        return self.mark_unknown()

    def read_class(self, cls: type, *, as_class: bool = False) -> TypeDescriptor:
        """Keep custom classes and enums distinct from primitive types.

        :param cls: Annotated Python class.
        :param as_class: Whether a class object is expected.
        :returns: A named reference with no retained class object.
        """
        name = read_class_name(cls)
        if type.__dict__["__module__"].__get__(cls) in (
            "builtins",
            "datetime",
            "decimal",
            "pathlib",
        ):
            primitive = TypeDescriptor("named", name=name)
            return (
                TypeDescriptor("generic", name="type", args=[primitive]) if as_class else primitive
            )
        kind = "enum" if issubclass(cls, Enum) else "class"
        self.references[name] = TypeDeclaration(name, kind)
        if kind == "class" and not as_class:
            kind = "instance"
        return TypeDescriptor(kind, name=name)

    def read_callable(self, arguments: object, result: object) -> TypeDescriptor:
        """Build a positional signature from a Callable annotation.

        :param arguments: Declared positional inputs or an unspecified parameter list.
        :param result: Return annotation.
        :returns: A callable descriptor.
        """
        if isinstance(arguments, list):
            parameters = [
                ParameterSpec(f"arg{i}", self.read_type(a), kind="positional_only")
                for i, a in enumerate(cast(list[object], arguments))
            ]
        else:
            parameters = [
                ParameterSpec("args", TypeDescriptor("unknown"), kind="var_positional"),
                ParameterSpec("kwargs", TypeDescriptor("unknown"), kind="var_keyword"),
            ]
        signature = CallableSignature(parameters, self.read_type(result, result=True))
        return TypeDescriptor("callable", signatures=(signature,))

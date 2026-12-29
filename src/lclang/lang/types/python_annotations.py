"""Translate trusted Python annotations into detached host type descriptors.

Defines ``AnnotationReader``, ``AliasScope``, ``MAX_ALIAS_EXPANSIONS``, ``read_hints``,
``has_forward_hint`` and ``is_annotation``.
"""

from annotationlib import Format, ForwardRef, get_annotations
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from enum import Enum
from inspect import Signature, getattr_static
from types import FunctionType, SimpleNamespace
from typing import (
    Annotated,
    Any,
    ClassVar,
    Final,
    Literal,
    Self,
    TypeAliasType,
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
from lclang.lang.types.python_type_names import read_class_name, read_type_identifier
from lclang.lang.types.type_declaration import TypeDeclaration
from lclang.lang.types.type_descriptor import TypeDescriptor

# Count alias visits per reader. A total budget also bounds work for branching
# aliases, while keeping ordinary chains well below Python's recursion limit.
MAX_ALIAS_EXPANSIONS = 64

type AliasScope = tuple[TypeAliasType, dict[object, object]]


def read_hints(
    reader: AnnotationReader,
    target: Any,
    owner: type | None = None,
    hints: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve annotations only during explicit registration of a trusted object.

    :param reader: Collector for unavailable hints.
    :param target: Function, method or class supplied by the host.
    :param owner: Class available for local recursive references.
    :param hints: Annotations already read from the selected Python signature.
    :returns: Hints including unresolved forward references, or an empty map on failure.
    """
    localns: dict[str, object] = {}
    if owner is not None:
        localns[read_class_name(owner)] = owner
        for variable in getattr_static(type, "__type_params__").__get__(owner):
            localns[variable.__name__] = variable
    if type(target) is FunctionType:
        for parameter in target.__type_params__:
            localns[parameter.__name__] = parameter
    metaclass = type(cast(object, target))
    if issubclass(metaclass, type) and any(
        type(getattr_static(metaclass, key, None)) is property
        for key in ("__type_params__", "__annotations__", "__module__", "__mro__", "__dict__")
    ):
        reader.incomplete = True
        return {}
    try:
        annotations = (
            hints if hints is not None else get_annotations(target, format=Format.FORWARDREF)
        )
        unresolved = {k: v for k, v in annotations.items() if has_forward_hint(v)}
        if unresolved:
            # Supplying resolved classes to get_type_hints would inspect their metaclass.
            if issubclass(metaclass, type):
                # A class resolves hints in its defining module. Keep only the
                # unresolved fields on a plain class with no host metaclass.
                subject: object = type(
                    "Hints",
                    (),
                    {
                        "__module__": getattr_static(type, "__module__").__get__(target),
                        "__annotations__": unresolved,
                    },
                )
                namespace = None
            else:
                subject = SimpleNamespace(__annotations__=unresolved)
                namespace = target.__globals__
            annotations.update(
                get_type_hints(
                    subject,
                    globalns=namespace,
                    localns=localns,
                    format=Format.FORWARDREF,
                )
            )
        return annotations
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
        or type(value) in (TypeVar, TypeAliasType, ForwardRef, str)
        or getattr_static(type, "__module__").__get__(type(value))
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

    :param classes: Python types seen only during the current registration.
    :param references: Opaque declarations filled in by explicit registration.
    :param incomplete: Whether a supported annotation was unavailable.
    :param receiver: Actual owner of a separately registered bound method.
    :param missing_members: Names of members with unresolved annotations.
    :param aliases: Active aliases and their type arguments, outermost first.
    :param expansions: Alias visits already charged to this reader.
    """

    references: dict[str, TypeDeclaration] = field(default_factory=dict[str, TypeDeclaration])
    classes: list[tuple[str, type]] = field(default_factory=list[tuple[str, type]])
    incomplete: bool = False
    receiver: type | None = None
    missing_members: set[str] = field(default_factory=set[str])
    aliases: list[AliasScope] = field(default_factory=list[AliasScope])
    expansions: int = 0

    def identify_class(self, cls: type) -> str:
        """Record the class until all hints in one registration have been read.

        :param cls: Python class referred to by a declaration or annotation.
        :returns: Identifier to check before publishing the registration.
        """
        name = read_type_identifier(cls)
        self.classes.append((name, cls))
        return name

    def mark_unknown(self, alias: str | None = None) -> TypeDescriptor:
        """Mark a gap without saving the annotation, exception or default value.

        :param alias: Alias label to retain for diagnostics.
        :returns: An unknown type for the affected position.
        """
        self.incomplete = True
        return TypeDescriptor("unknown", _alias=alias)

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
            for index in reversed(range(len(self.aliases))):
                _, scope = self.aliases[index]
                if annotation in scope:
                    # The argument in Batch[Batch[int]] belongs to the caller's scope.
                    active = self.aliases
                    self.aliases = active[:index]
                    try:
                        return self.read_type(scope[annotation], result=result)
                    finally:
                        self.aliases = active
            return TypeDescriptor("typevar", name=annotation.__name__)
        origin = get_origin(annotation)
        args = get_args(annotation)
        alias = annotation if type(annotation) is TypeAliasType else origin
        if type(alias) is TypeAliasType:
            return self.read_alias(alias, args, result)
        if origin is Annotated or origin is ClassVar or origin is Final:
            return self.read_type(args[0], result=result)
        if result and (origin is Awaitable or origin is Coroutine) and args:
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
        if origin is type and args:
            value = self.read_type(args[0])
            if value.kind in ("instance", "enum"):
                return TypeDescriptor("class", name=value.name)
            return TypeDescriptor("generic", name="type", args=(value,))
        if isinstance(origin, type) and args:
            return TypeDescriptor(
                "generic",
                name=self.identify_class(cast(Any, origin)),
                args=tuple(self.read_type(a) for a in args),
            )
        return self.mark_unknown()

    def read_alias(
        self, alias: TypeAliasType, args: tuple[Any, ...], result: bool
    ) -> TypeDescriptor:
        """Expand a trusted alias while keeping recursion local to its own branch.

        :param alias: Python alias, possibly lazy or recursive.
        :param args: Type arguments supplied at this use.
        :param result: Whether to unwrap an awaited result.
        :returns: The target type with unknowns for unresolved positions.
        :raises BaseException: If Python signals control flow during evaluation.
        """
        parameters = alias.__type_params__
        if (
            any(alias is active for active, _ in self.aliases)
            or self.expansions >= MAX_ALIAS_EXPANSIONS
            or len(parameters) != len(args)
            or not all(type(p) is TypeVar for p in parameters)
        ):
            return self.mark_unknown(alias.__name__)
        self.expansions += 1
        try:
            target = alias.__value__
        except Exception as error:
            if not is_ordinary_failure(error):
                raise
            return self.mark_unknown(alias.__name__)
        self.aliases.append((alias, dict(zip(parameters, args, strict=True))))
        try:
            return self.read_type(target, result=result)
        finally:
            self.aliases.pop()

    def read_class(self, cls: type) -> TypeDescriptor:
        """Keep custom classes and enums distinct from primitive types.

        :param cls: Annotated Python class.
        :returns: A named reference with no retained class object.
        """
        if getattr_static(type, "__module__").__get__(cls) in (
            "builtins",
            "datetime",
            "decimal",
            "pathlib",
        ):
            return TypeDescriptor("named", name=read_type_identifier(cls))
        name = self.identify_class(cls)
        kind = "enum" if issubclass(cls, Enum) else "class"
        self.references[name] = TypeDeclaration(name, kind)
        return TypeDescriptor("instance" if kind == "class" else kind, name=name)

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

"""Read callable signatures when a host registers trusted Python objects.

Defines ``ReceiverMode``, ``read_function``, ``resolve_callable``, ``read_signature``
and ``read_parameters``.
"""

from annotationlib import Format
from collections.abc import Callable
from inspect import Parameter, Signature, getattr_static, signature
from types import BuiltinFunctionType, FunctionType, MethodType
from typing import Any, Literal, cast, get_overloads

from lclang.error.native_wrap import is_ordinary_failure
from lclang.lang.types.callable_signature import CallableSignature, ParameterSpec
from lclang.lang.types.function_help import read_function_help
from lclang.lang.types.python_annotations import AnnotationReader, has_forward_hint, read_hints
from lclang.lang.types.type_descriptor import TypeDescriptor

# These unitless modes distinguish Python methods from callables without a receiver.
type ReceiverMode = Literal["plain", "bound", "unbound"]


def read_function(
    reader: AnnotationReader,
    function: Callable[..., object],
    *,
    owner: type | None = None,
    mode: ReceiverMode = "plain",
) -> tuple[TypeDescriptor, str]:
    """Read a callable or its overloads without accessing instance attributes.

    :param reader: Collector for this registration.
    :param function: Trusted function, method, callable object or constructor.
    :param owner: Class that defines a method.
    :param mode: Whether to omit a bound receiver or type an explicit one.
    :returns: The callable type and its summary, or an unknown type and empty text.
    """
    if type(function) is MethodType:
        instance = cast(object, cast(Any, function).__self__)
        owner = cast(type, instance) if issubclass(type(instance), type) else type(instance)
        reader.receiver = owner
    try:
        target, owner, mode, constructor = resolve_callable(function, owner, mode)
        if type(target) is not FunctionType and (
            constructor or type(target) is not BuiltinFunctionType
        ):
            return reader.mark_unknown(), ""
        overloads = get_overloads(target)
        shared = read_function_help(target.__doc__)
        signatures = tuple(
            read_signature(reader, f, owner, mode, constructor, shared, bool(overloads))
            for f in overloads or [target]
        )
    except Exception as error:
        if not is_ordinary_failure(error):
            raise
        return reader.mark_unknown(), ""
    return TypeDescriptor("callable", signatures=signatures), shared.get("", "")


def resolve_callable(
    function: Callable[..., object],
    owner: type | None,
    mode: ReceiverMode,
) -> tuple[Any, type | None, ReceiverMode, bool]:
    """Select a native function without invoking descriptors on a host object.

    :param function: Registered Python callable.
    :param owner: Optional class supplying the member.
    :param mode: Receiver convention supplied by the member reader.
    :returns: Raw implementation, owner, receiver convention and constructor flag.
    """
    if type(function) is MethodType:
        return cast(Any, function).__func__, owner, "bound", False
    if type(function) in (FunctionType, BuiltinFunctionType):
        return function, owner, mode, False
    constructor = issubclass(type(function), type)
    if constructor:
        owner = cast(type, function)
        target = getattr_static(owner, "__init__")
        if target is object.__init__:
            target = getattr_static(owner, "__new__")
    else:
        owner = type(function)
        target = getattr_static(owner, "__call__")
    descriptor_type = type(cast(object, target))
    mode = "bound" if constructor or descriptor_type is not staticmethod else "plain"
    if descriptor_type in (staticmethod, classmethod):
        target = target.__func__
    return target, owner, mode, constructor


def read_signature(
    reader: AnnotationReader,
    function: Callable[..., object],
    owner: type | None,
    mode: ReceiverMode,
    constructor: bool,
    shared: dict[str, str],
    overloaded: bool,
) -> CallableSignature:
    """Convert a signature to the types and parameters visible in LCL.

    :param reader: Collector for this registration.
    :param function: One function or overload.
    :param owner: Defining class for local forward references.
    :param mode: How to interpret the first positional slot.
    :param constructor: Whether the caller receives an instance of the owner.
    :param shared: Implementation help inherited by overloads.
    :param overloaded: Whether the declaration can override implementation help.
    :returns: A detached signature containing no Python defaults.
    :raises ValueError: If Python cannot supply a signature.
    """
    if type(function) in (classmethod, staticmethod):
        function = cast(Any, function).__func__
    shape = signature(function, annotation_format=Format.FORWARDREF, follow_wrapped=False)
    hints = {name: p.annotation for name, p in shape.parameters.items()}
    hints["return"] = shape.return_annotation
    if any(has_forward_hint(value) for value in hints.values()):
        hints.update(read_hints(reader, function, owner, hints))
    help_text = shared | read_function_help(function.__doc__) if overloaded else shared
    parameters = read_parameters(reader, shape, hints, mode, help_text)
    result = owner if constructor else hints["return"]
    return CallableSignature(
        parameters,
        reader.read_type(result, result=True),
        description=help_text.get("", ""),
        return_description=help_text.get("return", ""),
    )


def read_parameters(
    reader: AnnotationReader,
    shape: Signature,
    hints: dict[str, Any],
    mode: ReceiverMode,
    help_text: dict[str, str],
) -> tuple[ParameterSpec, ...]:
    """Preserve Python binding modes and discard default values.

    :param reader: Collector for this registration.
    :param shape: Python signature, used only during registration.
    :param hints: Annotations resolved by the host's defining scope.
    :param mode: Whether the first position is bound, explicit or an ordinary argument.
    :param help_text: Descriptions from the implementation and overload.
    :returns: Public arguments in declaration order.
    """
    entries = list(shape.parameters.values())
    if entries and entries[0].kind in (Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD):
        if mode == "bound":
            entries.pop(0)
        elif mode == "unbound" and hints[entries[0].name] is Parameter.empty:
            hints[entries[0].name] = TypeDescriptor("self")
    return tuple(
        ParameterSpec(
            p.name,
            reader.read_type(hints[p.name]),
            kind=p.kind.name.lower(),
            required=p.default is Parameter.empty,
            description=help_text.get(p.name, ""),
        )
        for p in entries
    )

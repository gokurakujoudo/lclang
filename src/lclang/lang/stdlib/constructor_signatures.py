"""Call signatures for Python value constructors exposed to LCL.

Defines ``declare_constructors``.
"""

from lclang.lang.stdlib.signature_types import (
    BINARY,
    BYTE_ARRAY,
    ELLIPSIS,
    INTEGER,
    ITEM,
    KEY,
    TEXT,
    TEXT_OR_BYTES,
    UNKNOWN,
    VALUE,
    make_generic,
    make_positional,
    make_union,
)
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor, TypeEnvironment


def declare_constructors(environment: TypeEnvironment, items: TypeDescriptor) -> None:
    """Describe builtin constructors by the types their calls produce.

    :param environment: Destination for constructor bindings.
    :param items: Input iterable sharing an element type with the result.
    """
    for name, parameter in (("bool", "object"), ("float", "x")):
        argument = make_positional(parameter, UNKNOWN, required=False)
        result = TypeDescriptor("named", name=name)
        environment.define_function(name, signatures=(CallableSignature((argument,), result),))
    for name in ("list", "tuple", "set", "frozenset"):
        source = make_positional("iterable", items, required=False)
        result = (
            make_generic("tuple", ITEM, ELLIPSIS) if name == "tuple" else make_generic(name, ITEM)
        )
        environment.define_function(name, signatures=(CallableSignature((source,), result),))
    for name, index in (("range", INTEGER), ("slice", UNKNOWN)):
        result = TypeDescriptor("named", name=name)
        start = make_positional("start", index)
        stop = make_positional("stop", index)
        step = make_positional("step", index, required=False)
        environment.define_function(
            name,
            signatures=(
                CallableSignature((stop,), result),
                CallableSignature((start, stop, step), result),
            ),
        )
    encoded = make_union(BINARY, BYTE_ARRAY)
    errors = ParameterSpec("errors", TEXT, required=False)
    environment.define_function(
        "bytes",
        signatures=(
            CallableSignature((ParameterSpec("source", UNKNOWN, required=False),), BINARY),
            CallableSignature(
                (ParameterSpec("source", TEXT), ParameterSpec("encoding", TEXT), errors), BINARY
            ),
        ),
    )
    environment.define_function(
        "str",
        signatures=(
            CallableSignature((ParameterSpec("object", UNKNOWN, required=False),), TEXT),
            CallableSignature(
                (
                    ParameterSpec("object", encoded, required=False),
                    ParameterSpec("encoding", TEXT, required=False),
                    errors,
                ),
                TEXT,
            ),
        ),
    )
    environment.define_function(
        "int",
        signatures=(
            CallableSignature((make_positional("x", UNKNOWN, required=False),), INTEGER),
            CallableSignature(
                (make_positional("x", TEXT_OR_BYTES), ParameterSpec("base", INTEGER)),
                INTEGER,
            ),
        ),
    )
    source_type = make_union(
        make_generic("Mapping", KEY, VALUE),
        make_generic("Iterable", make_generic("tuple", KEY, VALUE)),
    )
    source_map = make_positional("mapping", source_type)
    rows = make_positional("pairs", make_generic("Iterable", make_generic("list", UNKNOWN)))
    keywords = ParameterSpec("kwargs", VALUE, kind="var_keyword")
    environment.define_function(
        "dict",
        signatures=(
            CallableSignature((), make_generic("dict", UNKNOWN, UNKNOWN)),
            CallableSignature((keywords,), make_generic("dict", TEXT, VALUE)),
            CallableSignature((source_map,), make_generic("dict", KEY, VALUE)),
            CallableSignature(
                (source_map, keywords), make_generic("dict", make_union(KEY, TEXT), VALUE)
            ),
            CallableSignature((rows, keywords), make_generic("dict", UNKNOWN, UNKNOWN)),
        ),
    )

"""Python builtins available in canonical LCL Frames.

Defines ``declare_builtins``, ``declare_arithmetic`` and ``declare_extrema``.
"""

from lclang.lang.stdlib.constructor_signatures import declare_constructors
from lclang.lang.stdlib.signature_types import (
    BOOLEAN,
    DEFAULT,
    ELLIPSIS,
    INTEGER,
    ITEM,
    NONE,
    TEXT,
    TEXT_OR_BYTES,
    UNKNOWN,
    VALUE,
    make_callable,
    make_generic,
    make_positional,
    make_union,
)
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor, TypeEnvironment


def declare_builtins(environment: TypeEnvironment) -> None:
    """Describe the curated Python functions, including variadic iterable operations.

    :param environment: Destination for builtin signatures.
    """

    def add(name: str, result: TypeDescriptor, *parameters: ParameterSpec) -> None:
        """Register one non-overloaded builtin.

        :param name: Visible name.
        :param result: Return type.
        :param parameters: Parameters in calling order.
        """
        environment.define_function(name, signatures=(CallableSignature(parameters, result),))

    items = make_generic("Iterable", ITEM)
    iterable = make_positional("iterable", items)
    strict = ParameterSpec("strict", BOOLEAN, kind="keyword_only", required=False)
    key = ParameterSpec(
        "key",
        make_union(make_callable(UNKNOWN, make_positional("item", ITEM)), NONE),
        kind="keyword_only",
        required=False,
    )
    for name in ("all", "any"):
        add(name, BOOLEAN, iterable)
    for name in ("bin", "hex", "oct"):
        add(name, TEXT, make_positional("number", INTEGER))
    add("chr", TEXT, make_positional("i", INTEGER))
    add(
        "enumerate",
        make_generic("Iterator", make_generic("tuple", INTEGER, ITEM)),
        ParameterSpec("iterable", items),
        ParameterSpec("start", INTEGER, required=False),
    )
    add("filter", make_generic("Iterator", ITEM), make_positional("function", key.type), iterable)
    add(
        "format",
        TEXT,
        make_positional("value", UNKNOWN),
        make_positional("format_spec", TEXT, required=False),
    )
    add(
        "isinstance",
        BOOLEAN,
        make_positional("obj", UNKNOWN),
        make_positional("class_or_tuple", UNKNOWN),
    )
    add("len", INTEGER, make_positional("obj", TypeDescriptor("named", name="Sized")))
    callback = make_callable(VALUE, ParameterSpec("items", UNKNOWN, kind="var_positional"))
    add(
        "map",
        make_generic("Iterator", VALUE),
        make_positional("function", callback),
        iterable,
        ParameterSpec("iterables", make_generic("Iterable", UNKNOWN), kind="var_positional"),
        strict,
    )
    add("ord", INTEGER, make_positional("character", TEXT_OR_BYTES))
    add(
        "pow",
        UNKNOWN,
        ParameterSpec("base", UNKNOWN),
        ParameterSpec("exp", UNKNOWN),
        ParameterSpec("mod", UNKNOWN, required=False),
    )
    add("repr", TEXT, make_positional("obj", UNKNOWN))
    add(
        "reversed",
        make_generic("Iterator", ITEM),
        make_positional("sequence", make_generic("Reversible", ITEM)),
    )
    add(
        "sorted",
        make_generic("list", ITEM),
        iterable,
        key,
        ParameterSpec("reverse", BOOLEAN, kind="keyword_only", required=False),
    )
    add(
        "zip",
        make_generic("Iterator", make_generic("tuple", ITEM, ELLIPSIS)),
        ParameterSpec("iterables", items, kind="var_positional"),
        strict,
    )
    declare_arithmetic(environment, iterable)
    declare_extrema(environment, iterable, key)
    declare_constructors(environment, items)


def declare_arithmetic(environment: TypeEnvironment, iterable: ParameterSpec) -> None:
    """Distinguish numeric promotion from operations on date differences.

    :param environment: Destination for arithmetic overloads.
    :param iterable: Generic input for summation.
    """
    real = TypeDescriptor("named", name="float")
    duration = TypeDescriptor("named", name="timedelta")
    numeric = (
        (BOOLEAN, INTEGER),
        (INTEGER, INTEGER),
        (real, real),
        (TypeDescriptor("named", name="complex"), real),
        (duration, duration),
    )
    environment.define_function(
        "abs",
        signatures=tuple(
            CallableSignature((make_positional("x", operand),), result)
            for operand, result in numeric
        ),
    )
    divisions: list[CallableSignature] = []
    for left in (BOOLEAN, INTEGER, real):
        for right in (BOOLEAN, INTEGER, real):
            arguments = (make_positional("x", left), make_positional("y", right))
            result = real if real in (left, right) else INTEGER
            divisions.append(CallableSignature(arguments, make_generic("tuple", result, result)))
    divisions.append(
        CallableSignature(
            (make_positional("x", duration), make_positional("y", duration)),
            make_generic("tuple", INTEGER, duration),
        )
    )
    environment.define_function("divmod", signatures=divisions)
    digits = ParameterSpec("ndigits", make_union(INTEGER, BOOLEAN, NONE), required=False)
    number = ParameterSpec("number", real)
    environment.define_function(
        "round",
        signatures=(
            CallableSignature((ParameterSpec("number", BOOLEAN), digits), INTEGER),
            CallableSignature((ParameterSpec("number", INTEGER), digits), INTEGER),
            CallableSignature((number, ParameterSpec("ndigits", NONE, required=False)), INTEGER),
            CallableSignature(
                (number, ParameterSpec("ndigits", make_union(INTEGER, BOOLEAN))), real
            ),
        ),
    )
    flags = make_positional("iterable", make_generic("Iterable", BOOLEAN))
    environment.define_function(
        "sum",
        signatures=(
            CallableSignature((flags,), INTEGER),
            CallableSignature(
                (flags, ParameterSpec("start", BOOLEAN)), make_union(BOOLEAN, INTEGER)
            ),
            CallableSignature((iterable,), make_union(ITEM, INTEGER)),
            CallableSignature(
                (iterable, ParameterSpec("start", DEFAULT)), make_union(ITEM, DEFAULT)
            ),
        ),
    )


def declare_extrema(
    environment: TypeEnvironment, iterable: ParameterSpec, key: ParameterSpec
) -> None:
    """Restrict a default argument to the single-iterable forms of min and max.

    :param environment: Destination for both functions.
    :param iterable: Positional collection argument.
    :param key: Optional keyword-only comparison key.
    """
    values = (
        make_positional("arg1", ITEM),
        make_positional("arg2", ITEM),
        ParameterSpec("args", ITEM, kind="var_positional"),
    )
    fallback = ParameterSpec("default", DEFAULT, kind="keyword_only")
    for name in ("min", "max"):
        environment.define_function(
            name,
            signatures=(
                CallableSignature((iterable, key), ITEM),
                CallableSignature((iterable, fallback, key), make_union(ITEM, DEFAULT)),
                CallableSignature((*values, key), ITEM),
            ),
        )

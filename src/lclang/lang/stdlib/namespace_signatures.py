"""Static declarations for the reviewed namespaces and the environment view.

Defines ``describe_lookup``, ``declare_namespaces`` and ``declare_environment``.
"""

from lclang.lang.stdlib.signature_types import (
    BOOLEAN,
    DEFAULT,
    INTEGER,
    ITEM,
    KEY,
    NONE,
    TEXT,
    UNKNOWN,
    VALUE,
    make_generic,
    make_method,
    make_union,
)
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDeclaration,
    TypeDescriptor,
    TypeEnvironment,
)


def describe_lookup(name: str, result: TypeDescriptor, *parameters: ParameterSpec) -> MemberSpec:
    """Keep the omitted default separate from a caller's explicit fallback type.

    :param name: Operation that may find no item.
    :param result: Type of an item when present.
    :param parameters: Required arguments preceding the optional default.
    :returns: Method with one overload for each calling convention.
    """
    fallback = ParameterSpec("default", DEFAULT)
    signatures = (
        CallableSignature(parameters, make_union(result, NONE)),
        CallableSignature((*parameters, fallback), make_union(result, DEFAULT)),
    )
    return MemberSpec(name, TypeDescriptor("callable", signatures=signatures), kind="method")


def declare_namespaces(environment: TypeEnvironment) -> None:
    """Describe the four data namespaces without inspecting their runtime values.

    :param environment: Destination for namespace declarations and bindings.
    """
    items = make_union(make_generic("Iterable", ITEM), make_generic("AsyncIterable", ITEM))
    strings = make_union(make_generic("Iterable", TEXT), make_generic("AsyncIterable", TEXT))
    environment.define_namespace(
        "iter",
        members=(
            make_method("collect", make_generic("list", ITEM), ParameterSpec("values", items)),
            describe_lookup("first", ITEM, ParameterSpec("values", items)),
        ),
    )
    environment.define_namespace(
        "text",
        members=(
            make_method(
                "join", TEXT, ParameterSpec("separator", TEXT), ParameterSpec("values", strings)
            ),
            make_method(
                "lines",
                make_generic("list", TEXT),
                ParameterSpec("value", TEXT),
                ParameterSpec("keep_ends", BOOLEAN, kind="keyword_only", required=False),
            ),
        ),
    )
    mapping = make_generic("Mapping", KEY, VALUE)
    environment.define_namespace(
        "data",
        members=(
            make_method(
                "merge", mapping, ParameterSpec("mappings", mapping, kind="var_positional")
            ),
            describe_lookup(
                "lookup", VALUE, ParameterSpec("mapping", mapping), ParameterSpec("key", KEY)
            ),
        ),
    )
    # JSON text determines the contents of nested containers only at runtime.
    decoded = make_union(
        TEXT,
        INTEGER,
        TypeDescriptor("named", name="float"),
        BOOLEAN,
        NONE,
        make_generic("list", UNKNOWN),
        make_generic("dict", TEXT, UNKNOWN),
    )
    environment.define_namespace(
        "json",
        members=(
            make_method("encode", TEXT, ParameterSpec("value", UNKNOWN)),
            make_method("decode", decoded, ParameterSpec("value", TEXT)),
        ),
    )


def declare_environment(environment: TypeEnvironment) -> None:
    """Use the environment type argument for unbound dynamic attributes.

    :param environment: Destination for the generic declaration and the ``env`` binding.
    """
    environment.define_type(
        TypeDeclaration(
            "Environment",
            "class",
            type_parameters=(VALUE,),
            members=(
                describe_lookup("get", TEXT, ParameterSpec("name", TEXT)),
                make_method("field_names", make_generic("list", TEXT)),
            ),
            description="The type argument describes a name without a scoped override.",
        )
    )
    environment.define_variable(
        "env",
        make_generic("Environment", make_union(TEXT, NONE)),
        description="Resolve scoped overrides before using these attribute and get defaults.",
    )

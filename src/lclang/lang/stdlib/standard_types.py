"""Static type catalog for the canonical LCL environment.

Defines ``get_standard_types``, ``resolve_standard_members`` and ``declare_utilities``.
"""

from dataclasses import replace

from lclang.lang.stdlib.builtin_signatures import declare_builtins
from lclang.lang.stdlib.calendar_signatures import DAY_TYPE_ENTRY, declare_calendars
from lclang.lang.stdlib.namespace_signatures import declare_environment, declare_namespaces
from lclang.lang.stdlib.signature_types import (
    DATE,
    INTEGER,
    TEXT,
    UNKNOWN,
    make_callable,
    make_generic,
    make_method,
    make_positional,
    make_union,
)
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDeclaration,
    TypeDescriptor,
    TypeEnvironment,
    TypeSnapshot,
)


def get_standard_types() -> TypeSnapshot:
    """Describe the default root and builtin names without evaluating expressions.

    Each call builds an immutable catalog from explicit declarations. It neither
    looks up environment variables nor opens files or loads calendars. Pass the
    result to ``TypeEnvironment(base=...)`` to add application-specific names.

    :returns: Standard type declarations and visible bindings for a canonical Frame.
    """
    environment = TypeEnvironment()
    environment.define_function("lhs", signatures=(CallableSignature((), TEXT),))
    declare_builtins(environment)
    declare_utilities(environment)
    declare_namespaces(environment)
    declare_environment(environment)
    declare_calendars(environment)
    return environment.freeze()


def resolve_standard_members(declarations: dict[str, TypeDeclaration]) -> None:
    """Give the standard enum entry its class type for inference and editor queries.

    The version 1 catalog uses an enum descriptor for both the class and its members.
    Only the original namespace entry denotes the class. A host replacement can
    describe an ordinary enum value under the same name.

    :param declarations: Local copy of the merged declarations for one analysis.
    """
    calendars = declarations.get("calendars")
    if calendars is not None:
        members = tuple(
            (
                replace(member, type=replace(member.type, kind="class"))
                if member is DAY_TYPE_ENTRY
                else member
            )
            for member in calendars.members
        )
        declarations["calendars"] = replace(calendars, members=members)


def declare_utilities(environment: TypeEnvironment) -> None:
    """Record utility signatures and the members of a constructed ID generator.

    :param environment: Destination for non-namespace LCL utility bindings.
    """
    environment.define_function(
        "parse_ymd", signatures=(CallableSignature((ParameterSpec("ymd", TEXT),), DATE),)
    )
    environment.define_function(
        "to_ymd", signatures=(CallableSignature((ParameterSpec("d", DATE),), TEXT),)
    )
    path = ParameterSpec("fp", make_union(TEXT, make_generic("PathLike", TEXT)))
    encoding = ParameterSpec("encoding", TEXT, required=False)
    environment.define_function(
        "read_text_file", signatures=(CallableSignature((path, encoding), TEXT),)
    )
    function = make_callable(
        UNKNOWN,
        ParameterSpec("args", UNKNOWN, kind="var_positional"),
        ParameterSpec("kwargs", UNKNOWN, kind="var_keyword"),
    )
    builder = make_callable(function, make_positional("recurse", function))
    environment.define_function(
        "recursive", signatures=(CallableSignature((ParameterSpec("builder", builder),), function),)
    )
    environment.define_class(
        "SnowflakeGenerator",
        members=(
            MemberSpec("worker_id", INTEGER, kind="property"),
            MemberSpec("epoch_ms", INTEGER, kind="property"),
            make_method("next_id", INTEGER),
        ),
    )
    generator = TypeDescriptor("instance", name="SnowflakeGenerator")
    worker = ParameterSpec("worker_id", INTEGER)
    epoch = ParameterSpec("epoch_ms", INTEGER, kind="keyword_only", required=False)
    environment.define_function(
        "SnowflakeGenerator", signatures=(CallableSignature((worker, epoch), generator),)
    )

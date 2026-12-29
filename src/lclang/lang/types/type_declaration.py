"""Named host types and their visible bindings.

Defines ``MemberSpec``, ``bind_instance_signature``, ``make_instance_method``,
``get_unbound_method``, ``TypeDeclaration``, ``get_class_lineage``,
``iter_member_types`` and ``TypeBinding``.
"""

from collections.abc import Iterator, Sequence
from dataclasses import KW_ONLY, dataclass, field, replace
from weakref import ref

from lclang.error import DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.ast.operator_nodes import BinaryOperator, ComparisonOperator, UnaryOperator
from lclang.lang.common.binding_names import validate_qualified_name
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.types.callable_signature import CallableSignature, MethodBinding, copy_signature
from lclang.lang.types.declaration_validation import (
    Scalar,
    detach_location,
    freeze_sequence,
    require_declaration,
    validate_label,
    validate_scalar,
    validate_unique_names,
)
from lclang.lang.types.type_descriptor import TypeDescriptor

# Unitless tags distinguish callable members from values for lookup and argument binding.
METHOD_KINDS = ("method", "staticmethod", "classmethod", "operator")
MEMBER_KINDS = METHOD_KINDS + ("attribute", "property", "enum_member")
# Reuse the language's spellings for the operators whose results come from host methods.
OPERATORS = frozenset((*BinaryOperator, *UnaryOperator, *ComparisonOperator)) - {
    "not",
    "is",
    "is not",
    "in",
    "not in",
}


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
@dataclass(frozen=True, slots=True)
class MemberSpec:
    """Describe a member without accessing its implementation.

    :param name: Member identifier or operator spelling.
    :param type: Type of the attribute or bound callable.
    :param kind: Member category used for access and completion.
    :param description: Public help text.
    :param public_value: Optional explicitly published enum scalar.
    :param span: Optional host location for navigation.
    :raises LclValidationError: If the member has an invalid name, type or value.
    """

    name: str
    type: TypeDescriptor
    _: KW_ONLY
    kind: str = "attribute"
    description: str = ""
    public_value: Scalar = None
    span: SourceSpan | None = None
    _unbound: TypeDescriptor | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        """Validate access spelling and restrict enum values to public scalars."""
        require_declaration(
            type(self.kind) is str
            and self.kind in MEMBER_KINDS
            and type(self.name) is str
            and type(self.description) is str
            and type(self.type) is TypeDescriptor,
            "invalid member metadata",
        )
        require_declaration(
            self.name in OPERATORS if self.kind == "operator" else self.name.isidentifier(),
            "invalid member name or operator",
        )
        require_declaration(
            self.kind not in METHOD_KINDS or self.type.kind in ("callable", "unknown"),
            "methods and operators require a callable descriptor",
        )
        require_declaration(
            self.public_value is None or self.kind == "enum_member",
            "only enum members can publish a value",
        )
        validate_scalar(self.public_value)
        object.__setattr__(self, "span", detach_location(self.span))


def bind_instance_signature(signature: CallableSignature) -> CallableSignature:
    """Drop the implicit position and reserve its name if keywords can reach it.

    :param signature: Full Python overload.
    :returns: Bound overload with positional-only names still available to extra keywords.
    """
    params = signature.parameters
    if not params or not params[0].kind.startswith("positional"):
        return signature
    keyword = None
    if params[0].kind == "positional_or_keyword" and params[-1].kind == "var_keyword":
        keyword = params[0].name
    return copy_signature(
        signature, params[1:], signature.return_type, MethodBinding(bound_keyword=keyword)
    )


def make_instance_method(name: str, unbound: TypeDescriptor, description: str) -> MemberSpec:
    """Derive the bound signature from each complete Python overload.

    :param name: Public method name.
    :param unbound: Full callable descriptor, or unknown if inspection failed.
    :param description: Summary from the Python method.
    :returns: A bound member retaining its original signature for class access.
    """
    signatures = tuple(bind_instance_signature(s) for s in unbound.signatures)
    member = MemberSpec(
        name, replace(unbound, signatures=signatures), kind="method", description=description
    )
    object.__setattr__(member, "_unbound", unbound)
    return member


def get_unbound_method(member: MemberSpec) -> TypeDescriptor | None:
    """Read the complete callable for an instance method registered from Python.

    :param member: Detached declaration.
    :returns: The unbound method, or None for a member with a single declaration.
    """
    # Keep registration details private to this module alongside the constructor.
    return member._unbound  # pyright: ignore[reportPrivateUsage]


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
@dataclass(frozen=True, slots=True)
class TypeDeclaration:
    """Store the shape of a class, namespace or enum separately from its bindings.

    :param name: Stable type identifier.
    :param kind: One of ``class``, ``enum`` and ``namespace``.
    :param members: Member declarations in display order.
    :param type_parameters: Generic type variables in substitution order.
    :param _lineage: Opaque identity tokens for a registered Python class and its bases.
    :param description: Public help text.
    :param span: Optional host location for navigation.
    :raises LclValidationError: If the metadata is invalid or names repeat.
    """

    name: str
    kind: str
    _: KW_ONLY
    members: Sequence[MemberSpec] = ()
    type_parameters: Sequence[TypeDescriptor] = ()
    description: str = ""
    span: SourceSpan | None = None
    _lineage: tuple[ref[type], ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        """Detach member and parameter lists and check local name uniqueness."""
        validate_label(self.name, self.description)
        require_declaration(
            type(self.kind) is str and self.kind in ("class", "enum", "namespace"),
            "invalid declaration kind",
        )
        object.__setattr__(self, "span", detach_location(self.span))
        members = freeze_sequence(self.members, MemberSpec)
        parameters = freeze_sequence(self.type_parameters, TypeDescriptor)
        require_declaration(
            type(self._lineage) is tuple and all(type(token) is ref for token in self._lineage),
            "expected class identity references",
        )
        validate_unique_names(m.name for m in members)
        require_declaration(
            all(t.kind == "typevar" for t in parameters),
            "generic parameters must be type variables",
        )
        validate_unique_names(str(t.name) for t in parameters)
        for member in members:
            if member.kind == "enum_member":
                require_declaration(
                    self.kind == "enum"
                    and member.type.kind == "enum"
                    and member.type.name == self.name,
                    "enum member belongs to a different declaration",
                )
        object.__setattr__(self, "members", members)
        object.__setattr__(self, "type_parameters", parameters)


def get_class_lineage(declaration: TypeDeclaration) -> tuple[ref[type], ...]:
    """Read the identity tokens without consulting Python classes.

    :param declaration: A class definition or another named declaration.
    :returns: The class and its bases in resolution order, empty for manual types.
        Compare tokens by identity. Equality could invoke a host metaclass.
    """
    return declaration._lineage  # pyright: ignore[reportPrivateUsage]


def iter_member_types(
    declaration: TypeDeclaration, *, include_receivers: bool = True
) -> Iterator[TypeDescriptor]:
    """Include receiver references in snapshot validation and metadata masking.

    :param declaration: Type whose members may refer to other declarations.
    :param include_receivers: Whether to follow references absent from the public export.
    :returns: Member types for the requested view of the declaration.
    """
    for member in declaration.members:
        unbound = get_unbound_method(member) if include_receivers else None
        yield unbound or member.type


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
@dataclass(frozen=True, slots=True)
class TypeBinding:
    """Bind an LCL name to its declared type.

    :param name: Visible name, possibly qualified.
    :param type: Type used when resolving this name.
    :param kind: Variable, constant, function, class, enum or namespace.
    :param description: Public help text.
    :param masked: Whether to omit this binding from public metadata.
    :param span: Optional host location for navigation.
    :raises LclValidationError: If the name or metadata is invalid.
    """

    name: str
    type: TypeDescriptor
    _: KW_ONLY
    kind: str = "variable"
    description: str = ""
    masked: bool = False
    span: SourceSpan | None = None

    def __post_init__(self) -> None:
        """Check that the visible name and type agree with the binding kind."""
        validate_label(self.name, self.description)
        validate_qualified_name(self.name)
        require_declaration(
            type(self.kind) is str
            and type(self.type) is TypeDescriptor
            and type(self.masked) is bool,
            "invalid binding fields",
        )
        object.__setattr__(self, "span", detach_location(self.span))
        required = {
            "function": "callable",
            "class": "class",
            "enum": "enum",
            "namespace": "namespace",
        }
        require_declaration(
            self.kind in ("variable", "constant")
            or required.get(self.kind) == self.type.kind
            or self.kind == "function"
            and self.type.kind == "unknown",
            "incompatible binding kind and type",
        )

"""Collect host type declarations before freezing them for analysis.

Defines ``TypeEnvironment`` and ``publish_visible_type``.
"""

from collections.abc import Callable, Sequence
from dataclasses import replace

from lclang.error import DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.lang.common.binding_names import validate_real_conflicts
from lclang.lang.types.callable_signature import CallableSignature
from lclang.lang.types.declaration_validation import require_declaration, validate_unique_names
from lclang.lang.types.type_declaration import MemberSpec, TypeBinding, TypeDeclaration
from lclang.lang.types.type_descriptor import TypeDescriptor
from lclang.lang.types.type_snapshot import TypeSnapshot


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
class TypeEnvironment:
    """Build declarations in one writer and share only frozen snapshots.

    :param base: Optional starting snapshot. Local declarations may shadow it once.
    :raises LclValidationError: If the base is not a type snapshot.
    """

    def __init__(self, *, base: TypeSnapshot | None = None) -> None:
        """Keep the base separate to distinguish inherited and locally defined names.

        :param base: Catalog to extend without mutating it.
        :raises LclValidationError: If the input is not a snapshot.
        """
        require_declaration(base is None or type(base) is TypeSnapshot, "expected a type snapshot")
        self._base = base or TypeSnapshot({}, {})
        self._declarations: dict[str, TypeDeclaration] = {}
        self._bindings: dict[str, TypeBinding] = {}

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_type(self, declaration: TypeDeclaration) -> None:
        """Add a type without placing its name in expression scope.

        :param declaration: Named type definition.
        :raises LclValidationError: If the declaration is invalid or already registered.
        """
        require_declaration(type(declaration) is TypeDeclaration, "expected a type declaration")
        validate_unique_names((*self._declarations, declaration.name))
        self._declarations[declaration.name] = declaration

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_binding(self, binding: TypeBinding) -> None:
        """Introduce a visible name without reading a runtime value.

        :param binding: Type and display metadata for this name.
        :raises LclValidationError: If the name conflicts or the record is invalid.
        """
        require_declaration(type(binding) is TypeBinding, "expected a type binding")
        validate_unique_names((*self._bindings, binding.name))
        validate_real_conflicts((*self._base.bindings, *self._bindings, binding.name))
        inherited = self._base.bindings.get(binding.name)
        if inherited is not None and inherited.masked:
            binding = replace(binding, masked=True)
        self._bindings[binding.name] = binding

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_variable(
        self, name: str, annotation: TypeDescriptor, *, description: str = ""
    ) -> None:
        """Declare a variable before the host has its value.

        :param name: Visible binding name.
        :param annotation: Variable type.
        :param description: Public help text.
        :raises LclValidationError: If the binding is invalid or conflicts.
        """
        self.define_binding(TypeBinding(name, annotation, description=description))

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_constant(
        self, name: str, annotation: TypeDescriptor, *, description: str = ""
    ) -> None:
        """Declare a constant by type alone.

        :param name: Visible binding name.
        :param annotation: Constant type.
        :param description: Public help text.
        :raises LclValidationError: If the binding is invalid or conflicts.
        """
        self.define_binding(TypeBinding(name, annotation, kind="constant", description=description))

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_SIGNATURE)
    def define_function(
        self, name: str, *, signatures: Sequence[CallableSignature] = (), description: str = ""
    ) -> None:
        """Record all overloads of a visible function together.

        :param name: Visible binding name.
        :param signatures: One or more overloads.
        :param description: Public help text.
        :raises LclValidationError: If the name or signatures are invalid.
        """
        target = TypeDescriptor("callable", signatures=signatures)
        self.define_binding(TypeBinding(name, target, kind="function", description=description))

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_class(
        self, cls: str, *, members: Sequence[MemberSpec] = (), description: str = ""
    ) -> None:
        """Declare a class without implicitly publishing its constructor.

        :param cls: Stable class name.
        :param members: Public instance and class members.
        :param description: Public help text.
        :raises LclValidationError: If the declaration is invalid or conflicts.
        """
        self.define_type(TypeDeclaration(cls, "class", members=members, description=description))

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_enum(
        self, name: str, *, members: Sequence[MemberSpec] = (), description: str = ""
    ) -> None:
        """Publish a named enum and its visible member namespace together.

        :param name: Enum identifier and binding name.
        :param members: Named members with their own enum type.
        :param description: Public help text.
        :raises LclValidationError: If the declaration or binding is invalid.
        """
        publish_visible_type(
            self._declarations,
            self.define_binding,
            TypeDeclaration(name, "enum", members=members, description=description),
        )

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_namespace(
        self, name: str, *, members: Sequence[MemberSpec] = (), description: str = ""
    ) -> None:
        """Publish a namespace together with its members.

        :param name: Visible namespace identifier.
        :param members: Member declarations.
        :param description: Public help text.
        :raises LclValidationError: If the declaration or binding is invalid.
        """
        publish_visible_type(
            self._declarations,
            self.define_binding,
            TypeDeclaration(name, "namespace", members=members, description=description),
        )

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_member(self, owner: str, member: MemberSpec) -> None:
        """Add or replace a member while retaining the other declarations.

        :param owner: Previously registered type name.
        :param member: Host-supplied declaration.
        :raises LclValidationError: If the owner is missing or the member is invalid.
        """
        require_declaration(
            type(member) is MemberSpec and type(owner) is str, "expected a type name and member"
        )
        declaration = self._declarations.get(owner) or self._base.declarations.get(owner)
        if declaration is None:
            raise LclValidationError(
                "unknown member owner", code=DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR
            )
        entries = {m.name: m for m in declaration.members}
        entries[member.name] = member
        self._declarations[owner] = replace(declaration, members=tuple(entries.values()))

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_SIGNATURE)
    def define_operator(
        self, owner: str, operator: str, signatures: Sequence[CallableSignature]
    ) -> None:
        """Register an operator using bound signatures without a receiver parameter.

        :param owner: Previously registered type name.
        :param operator: LCL operator spelling.
        :param signatures: Supported operand lists and result types.
        :raises LclValidationError: If the owner, operator or overloads are invalid.
        """
        value = TypeDescriptor("callable", signatures=signatures)
        self.define_member(owner, MemberSpec(operator, value, kind="operator"))

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def freeze(self) -> TypeSnapshot:
        """Overlay local records on the base and copy both tables.

        :returns: A read-only snapshot independent of later registrations.
        :raises LclValidationError: If a reference has no matching declaration.
        """
        return TypeSnapshot(
            {**self._base.declarations, **self._declarations},
            {**self._base.bindings, **self._bindings},
        )


def publish_visible_type(
    declarations: dict[str, TypeDeclaration],
    bind: Callable[[TypeBinding], None],
    declaration: TypeDeclaration,
) -> None:
    """Validate both tables before publishing an enum or namespace.

    :param declarations: Mutable table of local definitions.
    :param bind: Binding operation that validates before publishing.
    :param declaration: Named type to expose.
    :raises LclValidationError: If either name already exists.
    """
    name = declaration.name
    validate_unique_names((*declarations, name))
    value = TypeDescriptor(declaration.kind, name=name)
    bind(TypeBinding(name, value, kind=declaration.kind, description=declaration.description))
    declarations[name] = declaration

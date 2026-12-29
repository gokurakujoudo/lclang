"""Collect host type declarations before freezing them for analysis.

Defines ``TypeEnvironment``.
"""

from collections.abc import Callable, Sequence
from dataclasses import replace
from enum import Enum
from typing import cast

from lclang.error import DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.lang.common.binding_names import validate_real_conflicts
from lclang.lang.types.callable_signature import CallableSignature
from lclang.lang.types.declaration_validation import (
    freeze_sequence,
    require_declaration,
    validate_unique_names,
)
from lclang.lang.types.python_annotations import AnnotationReader
from lclang.lang.types.python_members import read_declaration
from lclang.lang.types.python_signatures import read_function
from lclang.lang.types.python_type_names import check_class_origins
from lclang.lang.types.type_declaration import MemberSpec, TypeBinding, TypeDeclaration
from lclang.lang.types.type_descriptor import TypeDescriptor
from lclang.lang.types.type_registration import (
    publish_visible_type,
    record_hints,
    register_annotation,
)
from lclang.lang.types.type_snapshot import (
    TypeSnapshot,
    collect_class_origins,
    collect_unavailable,
    get_inferred_names,
)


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
        self._inferred: dict[str, TypeDeclaration] = {}
        self._origins = collect_class_origins(self._base)
        self._gaps = collect_unavailable(self._base)

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_type(self, declaration: TypeDeclaration) -> None:
        """Add a type without placing its name in expression scope.

        :param declaration: Named type definition.
        :raises LclValidationError: If the declaration is invalid or already registered.
        """
        require_declaration(type(declaration) is TypeDeclaration, "expected a type declaration")
        validate_unique_names((*self._declarations, declaration.name))
        self._declarations[declaration.name] = declaration
        self._gaps = {s for s in self._gaps if s[0] != declaration.name or s[1] is None}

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
        self._gaps.discard((binding.name, None))

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_variable(self, name: str, annotation: object, *, description: str = "") -> None:
        """Declare a variable before the host has its value.

        :param name: Visible binding name.
        :param annotation: Explicit descriptor or trusted Python annotation.
        :param description: Public help text.
        :raises LclValidationError: If the binding is invalid or conflicts.
        """
        register_annotation(
            self.define_binding,
            self._inferred,
            self._gaps,
            self._origins,
            name,
            "variable",
            annotation,
            description,
        )

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_constant(self, name: str, annotation: object, *, description: str = "") -> None:
        """Declare a constant by type alone.

        :param name: Visible binding name.
        :param annotation: Explicit descriptor or trusted Python annotation.
        :param description: Public help text.
        :raises LclValidationError: If the binding is invalid or conflicts.
        """
        register_annotation(
            self.define_binding,
            self._inferred,
            self._gaps,
            self._origins,
            name,
            "constant",
            annotation,
            description,
        )

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_SIGNATURE)
    def define_function(
        self,
        name: str,
        function: Callable[..., object] | None = None,
        *,
        signatures: Sequence[CallableSignature] = (),
        description: str = "",
    ) -> None:
        """Record all overloads of a visible function together.

        :param name: Visible binding name.
        :param function: Trusted Python callable to inspect when no signatures are supplied.
        :param signatures: Explicit overloads that take precedence over inspection.
        :param description: Public help text.
        :raises LclValidationError: If the name, signatures or Python type identities conflict.
        """
        reader = AnnotationReader()
        require_declaration(
            function is None or callable(function),
            "expected a callable",
            DataModelErrorCode.E81_INVALID_SIGNATURE,
        )
        overloads = freeze_sequence(
            signatures, CallableSignature, DataModelErrorCode.E81_INVALID_SIGNATURE
        )
        if function is None or overloads:
            target = TypeDescriptor("callable", signatures=overloads)
        else:
            target, summary = read_function(reader, function)
            if type(description) is str and not description:
                description = summary
        additions = check_class_origins(self._origins, reader.classes)
        self.define_binding(TypeBinding(name, target, kind="function", description=description))
        self._origins.update(additions)
        record_hints(self._inferred, self._gaps, name, reader)

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_class(
        self, cls: str | type, *, members: Sequence[MemberSpec] = (), description: str = ""
    ) -> None:
        """Declare a class without implicitly publishing its constructor.

        :param cls: Stable class name or trusted Python class.
        :param members: Explicit declarations overriding inferred members of the same name.
        :param description: Public help text.
        :raises LclValidationError: If the declaration is invalid or conflicts.
        """
        reader = AnnotationReader()
        require_declaration(
            type(cls) is str or issubclass(type(cls), type), "expected a class name or Python class"
        )
        name = cls if type(cls) is str else reader.identify_class(cast(type, cls))
        owner = None if type(cls) is str else cast(type, cls)
        declaration = read_declaration(reader, name, "class", owner, members, description)
        additions = check_class_origins(self._origins, reader.classes)
        self.define_type(declaration)
        self._origins.update(additions)
        record_hints(self._inferred, self._gaps, name, reader, declaration=True)

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_enum(
        self,
        name: str,
        enum_type: type[Enum] | None = None,
        *,
        members: Sequence[MemberSpec] = (),
        description: str = "",
    ) -> None:
        """Publish a named enum and its visible member namespace together.

        :param name: Visible name and, for a manual enum, the type identifier.
        :param enum_type: Trusted enum class whose member names may be published.
        :param members: Named members with their own enum type.
        :param description: Public help text.
        :raises LclValidationError: If the declaration, binding or class identity conflicts.
        """
        reader = AnnotationReader()
        identifier = name if enum_type is None else reader.identify_class(enum_type)
        declaration = read_declaration(reader, identifier, "enum", enum_type, members, description)
        additions = check_class_origins(self._origins, reader.classes)
        publish_visible_type(
            self._declarations, self.define_binding, self._gaps, declaration, alias=name
        )
        self._origins.update(additions)

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_namespace(
        self,
        name: str,
        namespace_type: type | None = None,
        *,
        members: Sequence[MemberSpec] = (),
        description: str = "",
    ) -> None:
        """Publish a namespace together with its members.

        :param name: Visible namespace identifier.
        :param namespace_type: Trusted class that describes the exposed object.
        :param members: Member declarations.
        :param description: Public help text.
        :raises LclValidationError: If the declaration, binding or class identity conflicts.
        """
        reader = AnnotationReader()
        declaration = read_declaration(
            reader, name, "namespace", namespace_type, members, description
        )
        additions = check_class_origins(self._origins, reader.classes)
        publish_visible_type(self._declarations, self.define_binding, self._gaps, declaration)
        self._origins.update(additions)
        record_hints(self._inferred, self._gaps, name, reader, declaration=True)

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
        declaration = (
            self._declarations.get(owner)
            or self._base.declarations.get(owner)
            or self._inferred.get(owner)
        )
        if declaration is None:
            raise LclValidationError(
                "unknown member owner", code=DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR
            )
        entries = {m.name: m for m in declaration.members}
        entries[member.name] = member
        self._declarations[owner] = replace(declaration, members=tuple(entries.values()))
        self._gaps.discard((owner, member.name))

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
        inferred = get_inferred_names(self._base).union(
            self._inferred.keys() - self._base.declarations.keys()
        )
        return TypeSnapshot(
            {**self._inferred, **self._base.declarations, **self._declarations},
            {**self._base.bindings, **self._bindings},
            _unavailable=frozenset(self._gaps),
            _origins=self._origins,
            _inferred=inferred.difference(self._declarations),
        )

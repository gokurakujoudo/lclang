"""Register visible types and preserve unresolved annotation sites.

Defines ``AnnotationRegistry``.
"""

from collections.abc import Callable
from inspect import getattr_static
from weakref import ref

from lclang.lang.types.declaration_validation import require_declaration, validate_unique_names
from lclang.lang.types.python_annotations import AnnotationReader, is_annotation
from lclang.lang.types.python_type_names import check_class_origins
from lclang.lang.types.type_declaration import TypeBinding, TypeDeclaration, get_class_lineage
from lclang.lang.types.type_descriptor import TypeDescriptor
from lclang.lang.types.type_snapshot import TypeSnapshot, collect_class_origins, collect_unavailable


class AnnotationRegistry:
    """Track Python identities, inferred types and gaps across registrations."""

    def __init__(self, base: TypeSnapshot) -> None:
        """Reuse weak identities from the parent without retaining its classes.

        :param base: Frozen declarations inherited by the environment.
        """
        self.inferred: dict[str, TypeDeclaration] = {}
        self.origins = collect_class_origins(base)
        self._tokens = {
            id(cls): token
            for declaration in base.declarations.values()
            for token in get_class_lineage(declaration)
            if (cls := token()) is not None
        }
        self.gaps = collect_unavailable(base)

    def read_class_lineage(self, cls: type) -> tuple[ref[type], ...]:
        """Share identity tokens between declarations without hashing host classes.

        :param cls: Trusted Python class being registered.
        :returns: The class and its Python bases. A reused ID gets a fresh token.
        """
        lineage: list[ref[type]] = []
        bases: tuple[type, ...] = getattr_static(type, "__mro__").__get__(cls)
        for base in bases:
            token = self._tokens.get(id(base))
            if token is None or token() is not base:
                token = ref(base)
            lineage.append(token)
        return tuple(lineage)

    def record_declaration(self, declaration: TypeDeclaration) -> None:
        """Replace inherited warnings and remember weak identities for later registrations.

        :param declaration: The newly published type.
        """
        self.gaps = {s for s in self.gaps if s[0] != declaration.name or s[1] is None}
        for token in get_class_lineage(declaration):
            if (cls := token()) is not None:
                self._tokens[id(cls)] = token

    def publish_visible_type(
        self,
        declarations: dict[str, TypeDeclaration],
        bind: Callable[[TypeBinding], None],
        declaration: TypeDeclaration,
        reader: AnnotationReader,
        *,
        alias: str | None = None,
    ) -> None:
        """Validate both tables before publishing an enum or namespace.

        :param declarations: Mutable table of local definitions.
        :param bind: Binding operation that validates before publishing.
        :param reader: Python identities and annotations from this declaration.
        :param declaration: Named type to expose.
        :param alias: Optional visible name for a Python enum.
        :raises LclValidationError: If a name already exists or a class identity conflicts.
        """
        additions = check_class_origins(self.origins, reader.classes)
        name = declaration.name
        validate_unique_names((*declarations, name))
        value = TypeDescriptor(declaration.kind, name=name)
        bind(
            TypeBinding(
                name if alias is None else alias,
                value,
                kind=declaration.kind,
                description=declaration.description,
            )
        )
        declarations[name] = declaration
        self.record_declaration(declaration)
        self.record_hints(name, reader, additions, declaration=True)

    def register_hint(
        self,
        bind: Callable[[TypeBinding], None],
        name: str,
        kind: str,
        annotation: object,
        description: str,
    ) -> None:
        """Read a type without inspecting any runtime value for the binding.

        :param bind: Registration operation for the resulting binding.
        :param name: Visible binding name.
        :param kind: Variable or constant.
        :param annotation: Manual type descriptor or Python type hint.
        :param description: Public help text.
        :raises LclValidationError: If the input is invalid or a class identity conflicts.
        """
        require_declaration(
            type(annotation) is TypeDescriptor or is_annotation(annotation),
            "expected a type annotation",
        )
        reader = AnnotationReader()
        target = reader.read_type(annotation)
        additions = check_class_origins(self.origins, reader.classes)
        bind(TypeBinding(name, target, kind=kind, description=description))
        self.record_hints(name, reader, additions)

    def record_hints(
        self,
        name: str,
        reader: AnnotationReader,
        additions: dict[str, ref[type]],
        *,
        declaration: bool = False,
    ) -> None:
        """Retain only detached metadata after successful registration.

        :param name: Registered name.
        :param reader: Hints collected for this registration.
        :param additions: Weak references validated before publication.
        :param declaration: Whether the reader inspected a class, enum or namespace.
        """
        self.origins.update(additions)
        self.inferred.update(reader.references)
        if reader.incomplete:
            self.gaps.add((name, "" if declaration else None))
        self.gaps.update((name, member) for member in reader.missing_members)

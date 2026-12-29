"""Register visible types and preserve unresolved annotation sites.

Defines ``publish_visible_type``, ``register_annotation`` and ``record_hints``.
"""

from collections.abc import Callable
from weakref import ref

from lclang.lang.types.declaration_validation import require_declaration, validate_unique_names
from lclang.lang.types.python_annotations import AnnotationReader, is_annotation
from lclang.lang.types.python_type_names import check_class_origins
from lclang.lang.types.type_declaration import TypeBinding, TypeDeclaration
from lclang.lang.types.type_descriptor import TypeDescriptor


def publish_visible_type(
    declarations: dict[str, TypeDeclaration],
    bind: Callable[[TypeBinding], None],
    gaps: set[tuple[str, str | None]],
    declaration: TypeDeclaration,
    *,
    alias: str | None = None,
) -> None:
    """Validate both tables before publishing an enum or namespace.

    :param declarations: Mutable table of local definitions.
    :param bind: Binding operation that validates before publishing.
    :param gaps: Unresolved annotation sites inherited from the base.
    :param declaration: Named type to expose.
    :param alias: Optional visible name for a Python enum.
    :raises LclValidationError: If either name already exists.
    """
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
    gaps.difference_update({site for site in gaps if site[0] == name and site[1] is not None})


def register_annotation(
    bind: Callable[[TypeBinding], None],
    inferred: dict[str, TypeDeclaration],
    gaps: set[tuple[str, str | None]],
    origins: dict[str, ref[type]],
    name: str,
    kind: str,
    annotation: object,
    description: str,
) -> None:
    """Read a type without inspecting any runtime value for the binding.

    :param bind: Registration operation for the resulting binding.
    :param inferred: Fallback declarations for nominal references.
    :param gaps: Names whose annotations could not be resolved.
    :param origins: Python class identities already associated with this environment.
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
    additions = check_class_origins(origins, reader.classes)
    bind(TypeBinding(name, target, kind=kind, description=description))
    origins.update(additions)
    record_hints(inferred, gaps, name, reader)


def record_hints(
    inferred: dict[str, TypeDeclaration],
    gaps: set[tuple[str, str | None]],
    name: str,
    reader: AnnotationReader,
    *,
    declaration: bool = False,
) -> None:
    """Retain only detached metadata after successful registration.

    :param inferred: Fallback declarations for nominal references.
    :param gaps: Names with unresolved annotations.
    :param name: Registered name.
    :param reader: Hints collected for this registration.
    :param declaration: Whether inspection targeted a class or namespace.
    """
    inferred.update(reader.references)
    if reader.incomplete:
        gaps.add((name, "" if declaration else None))
    gaps.update((name, member) for member in reader.missing_members)

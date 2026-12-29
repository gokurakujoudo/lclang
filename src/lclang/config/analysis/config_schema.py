"""Describe expected types for configuration paths and export public field hints.

Defines ``ConfigField``, ``ConfigSchema``, ``FieldAnnotationReader``, ``split_field_path``,
``can_overlap`` and ``get_registered_fields``.
"""

from annotationlib import ForwardRef
from collections.abc import Sequence
from dataclasses import KW_ONLY, dataclass
from typing import override

from lclang.error import ConfigurationErrorCode, DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.lang.common.binding_names import LCL_RESERVED_NAMES
from lclang.lang.types.declaration_validation import (
    Scalar,
    is_record_sequence,
    require_declaration,
    validate_scalar,
)
from lclang.lang.types.python_annotations import AnnotationReader, is_annotation
from lclang.lang.types.type_descriptor import TypeDescriptor
from lclang.lang.types.type_metadata import TYPE_METADATA_SCHEMA_VERSION, export_type_descriptor

# These unitless names denote the scalar builtins accepted as bare field hints.
# A field has no defining Python scope in which to resolve other references.
FIELD_SCALAR_NAMES = frozenset(("int", "str", "bool", "float", "bytes"))


class FieldAnnotationReader(AnnotationReader):
    """Resolve field references only where the annotation reader expects a type."""

    @override
    def read_type(self, annotation: object, *, result: bool = False) -> TypeDescriptor:
        """Check bare names without evaluating text or interpreting literal values.

        :param annotation: Field type or nested type argument.
        :param result: Whether the result is automatically awaited.
        :returns: The corresponding field type, detached from Python values.
        :raises LclValidationError: If a reference needs an external namespace.
        """
        if type(annotation) is ForwardRef:
            annotation = annotation.__forward_arg__
        if type(annotation) is str:
            require_declaration(
                annotation in FIELD_SCALAR_NAMES,
                "Unresolved field type. Supply a Python type or an explicit type descriptor.",
            )
            return TypeDescriptor("named", name=annotation)
        return super().read_type(annotation, result=result)


def split_field_path(path: str, *, pattern: bool) -> tuple[str, ...]:
    """Check the spelling of a configuration field or registration pattern.

    :param path: Dotted field name or pattern.
    :param pattern: Whether a complete segment may be a wildcard.
    :returns: Identifier segments in lookup order.
    :raises LclValidationError: If the spelling cannot name a configuration field.
    """
    if type(path) is str and not path.startswith("__"):
        parts = tuple(path.split("."))
        if all(
            (pattern and part == "*") or (part.isidentifier() and part not in LCL_RESERVED_NAMES)
            for part in parts
        ):
            return parts
    raise LclValidationError(
        "Invalid configuration field pattern." if pattern else "Invalid configuration field path.",
        code=ConfigurationErrorCode.E41_INVALID_FIELD_PATTERN,
    )


def can_overlap(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    """Check whether two paths of the same depth can name a common field.

    :param left: Segments of a registered pattern.
    :param right: Segments of a pattern or concrete lookup path.
    :returns: Whether every pair agrees or contains a wildcard.
    """
    return all(a == b or a == "*" or b == "*" for a, b in zip(left, right, strict=True))


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
@dataclass(frozen=True, slots=True)
class ConfigField:
    """Describe one field rule independently of any configuration or runtime value.

    :param pattern: Exact name or pattern with single-segment wildcards.
    :param type: Expected type of the final definition.
    :param description: Public documentation for the editor.
    :param allowed_values: Public JSON scalars offered as suggestions.
    :param default_display: Text to display for a default, never an expression to evaluate.
    :raises LclValidationError: If the path, type or display metadata is invalid.
    """

    pattern: str
    type: TypeDescriptor
    _: KW_ONLY
    description: str = ""
    allowed_values: tuple[Scalar, ...] = ()
    default_display: str | None = None

    def __post_init__(self) -> None:
        """Keep public metadata independent of caller-owned containers.

        :raises LclValidationError: If any field has an unsupported value.
        """
        split_field_path(self.pattern, pattern=True)
        require_declaration(type(self.type) is TypeDescriptor, "expected a field type")
        require_declaration(
            type(self.description) is str
            and (self.default_display is None or type(self.default_display) is str),
            "field descriptions and displayed defaults must be text",
        )
        require_declaration(type(self.allowed_values) is tuple, "expected a tuple of field hints")
        for value in self.allowed_values:
            validate_scalar(value)


@guard_constructor(LclValidationError, ConfigurationErrorCode.E41_INVALID_FIELD_PATTERN)
class ConfigSchema:
    """Register field rules in one writer before checking configuration sources.

    Exact paths take precedence. Among matching patterns, the one with fewer
    wildcards wins. The schema rejects ties before analyzing a document.
    """

    def __init__(self) -> None:
        """Partition wildcard rules by path depth and number of wildcard segments."""
        self._fields: dict[str, ConfigField] = {}
        self._patterns: dict[int, dict[int, dict[tuple[str, ...], ConfigField]]] = {}

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def define_field(
        self,
        pattern: str,
        annotation: object,
        *,
        description: str = "",
        allowed_values: Sequence[Scalar] = (),
        default_display: str | None = None,
    ) -> None:
        """Register one rule and retain only its descriptor and public hints.

        :param pattern: Dotted path in which each ``*`` matches exactly one name.
        :param annotation: Explicit type descriptor or trusted Python annotation.
        :param description: Public explanation of the field.
        :param allowed_values: Public scalar suggestions, independent of type checking.
        :param default_display: Display text that never supplies a missing value.
        :raises LclValidationError: If the rule is invalid or conflicts with another rule.
        """
        parts = split_field_path(pattern, pattern=True)
        count = parts.count("*")
        peers = self._patterns.get(len(parts), {}).get(count, {})
        if pattern in self._fields or any(can_overlap(other, parts) for other in peers):
            raise LclValidationError(
                "Two equally specific field rules match the same path.",
                code=ConfigurationErrorCode.E41_FIELD_RULE_CONFLICT,
            )
        require_declaration(
            type(annotation) is TypeDescriptor or is_annotation(annotation),
            "expected a type annotation",
        )
        require_declaration(
            is_record_sequence(allowed_values), "expected a sequence of field hints"
        )
        field = ConfigField(
            pattern,
            FieldAnnotationReader().read_type(annotation),
            description=description,
            allowed_values=tuple(allowed_values),
            default_display=default_display,
        )
        self._fields[pattern] = field
        if count:
            groups = self._patterns.setdefault(len(parts), {})
            groups.setdefault(count, {})[parts] = field

    @guard_failure(LclValidationError, ConfigurationErrorCode.E41_INVALID_FIELD_PATTERN)
    def get_field(self, path: str) -> ConfigField | None:
        """Choose the most specific rule for a concrete field.

        :param path: Dotted configuration name without wildcards.
        :returns: The matching rule, or None for an unconstrained field.
        :raises LclValidationError: If the path is invalid.
        """
        parts = split_field_path(path, pattern=False)
        if path in self._fields:
            return self._fields[path]
        groups = self._patterns.get(len(parts), {})
        for count in sorted(groups):
            for pattern, field in groups[count].items():
                if can_overlap(pattern, parts):
                    return field
        return None

    @guard_failure(LclValidationError, DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR)
    def export_metadata(self) -> dict[str, object]:
        """Encode rules in Unicode pattern order using the host type metadata format.

        :returns: Fresh JSON data with a schema version and a table keyed by pattern.
        """
        return {
            "schema_version": TYPE_METADATA_SCHEMA_VERSION,
            "fields": {
                pattern: {
                    "type": export_type_descriptor(field.type),
                    "description": field.description,
                    "allowed_values": list(field.allowed_values),
                    "default_display": field.default_display,
                }
                for pattern, field in sorted(self._fields.items())
            },
        }


def get_registered_fields(schema: ConfigSchema) -> tuple[ConfigField, ...]:
    """Take a field snapshot for completion without retaining a mutable schema.

    :param schema: Validated rules from a single writer.
    :returns: Immutable records in registration order, including unused patterns.
    """
    # Only the module that owns the rule table exposes its contents to analysis.
    return tuple(schema._fields.values())  # pyright: ignore[reportPrivateUsage]

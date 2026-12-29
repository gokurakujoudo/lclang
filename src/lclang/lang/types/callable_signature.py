"""Type-only callable contracts.

Defines ``ParameterSpec``, ``CallableSignature``, ``validate_parameters``,
``MethodBinding``, ``get_method_binding`` and ``copy_signature``.
"""

from collections.abc import Sequence
from dataclasses import KW_ONLY, dataclass, field, replace

from lclang.error import DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.types.declaration_validation import freeze_sequence, require_declaration
from lclang.lang.types.type_descriptor import TypeDescriptor

# Unitless parameter tags follow Python's five parameter categories in binding order.
PARAMETER_KINDS = (
    "positional_only",
    "positional_or_keyword",
    "var_positional",
    "keyword_only",
    "var_keyword",
)
# The two variadic groups can always consume zero arguments.
VARIADIC_KINDS = ("var_positional", "var_keyword")


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_SIGNATURE)
@dataclass(frozen=True, slots=True)
class ParameterSpec:
    """Describe one argument without holding its default value.

    :param name: Unique parameter name within the signature.
    :param type: Declared input type.
    :param kind: How callers may pass this argument.
    :param required: Whether omission is an error. Variadic groups are optional.
    :param description: Host-provided help text.
    :raises LclValidationError: If a field is invalid.
    """

    name: str
    type: TypeDescriptor
    _: KW_ONLY
    kind: str = "positional_or_keyword"
    required: bool = True
    description: str = ""

    def __post_init__(self) -> None:
        """Validate parameter fields and normalize variadic groups."""
        require_declaration(
            type(self.name) is str
            and self.name.isidentifier()
            and type(self.type) is TypeDescriptor
            and type(self.kind) is str
            and self.kind in PARAMETER_KINDS
            and type(self.required) is bool
            and type(self.description) is str,
            "invalid parameter declaration",
            DataModelErrorCode.E81_INVALID_SIGNATURE,
        )
        if self.kind in VARIADIC_KINDS:
            object.__setattr__(self, "required", False)


def validate_parameters(parameters: Sequence[ParameterSpec]) -> None:
    """Check binding order, uniqueness and default placement.

    :param parameters: Detached, individually validated parameters.
    :raises LclValidationError: If argument binding would be ambiguous.
    """
    names: set[str] = set()
    previous = -1
    optional = False
    for parameter in parameters:
        rank = PARAMETER_KINDS.index(parameter.kind)
        require_declaration(
            parameter.name not in names
            and rank >= previous
            and not (rank == previous and parameter.kind in VARIADIC_KINDS),
            "duplicate or misordered parameter",
            DataModelErrorCode.E81_INVALID_SIGNATURE,
        )
        if parameter.kind in ("positional_only", "positional_or_keyword"):
            require_declaration(
                not (optional and parameter.required),
                "required positional parameter follows a default",
                DataModelErrorCode.E81_INVALID_SIGNATURE,
            )
            optional = not parameter.required
        previous = rank
        names.add(parameter.name)


@dataclass(frozen=True, slots=True)
class MethodBinding:
    """Keep the receiver constraints of a Python method when it becomes a value.

    :param generic_owner: Class type to specialize from an explicit receiver.
    :param bound_keyword: Parameter name already filled by instance access.
    """

    generic_owner: TypeDescriptor | None = None
    bound_keyword: str | None = None


@guard_constructor(LclValidationError, DataModelErrorCode.E81_INVALID_SIGNATURE)
@dataclass(frozen=True, slots=True)
class CallableSignature:
    """Describe one overload and its LCL result after automatic awaiting.

    :param parameters: Parameters in binding order.
    :param return_type: Type visible to the caller.
    :param description: Help text for this overload.
    :param return_description: Meaning of the result.
    :raises LclValidationError: If the signature is invalid.
    """

    parameters: Sequence[ParameterSpec]
    return_type: TypeDescriptor
    _: KW_ONLY
    description: str = ""
    return_description: str = ""
    _binding: MethodBinding = field(default=MethodBinding(), init=False, repr=False)

    def __post_init__(self) -> None:
        """Check the parameter list and retain a detached tuple."""
        parameters = freeze_sequence(
            self.parameters, ParameterSpec, DataModelErrorCode.E81_INVALID_SIGNATURE
        )
        validate_parameters(parameters)
        require_declaration(
            type(self.return_type) is TypeDescriptor
            and type(self.description) is str
            and type(self.return_description) is str,
            "invalid signature result or description",
            DataModelErrorCode.E81_INVALID_SIGNATURE,
        )
        object.__setattr__(self, "parameters", parameters)


def get_method_binding(signature: CallableSignature) -> MethodBinding:
    """Read the constraints attached to this overload during registration or lookup.

    :param signature: Callable overload.
    :returns: Receiver constraints, empty for a plain function.
    """
    # Keep the implementation metadata out of the public constructor and export.
    return signature._binding  # pyright: ignore[reportPrivateUsage]


def copy_signature(
    signature: CallableSignature,
    parameters: Sequence[ParameterSpec],
    return_type: TypeDescriptor,
    binding: MethodBinding | None = None,
) -> CallableSignature:
    """Preserve method binding across type substitutions, including stored aliases.

    :param signature: Original overload supplying help text and binding information.
    :param parameters: Parameter types after substitution or receiver binding.
    :param return_type: Type visible at this access.
    :param binding: New receiver constraints, if access changes the binding.
    :returns: A detached overload with its receiver constraints.
    """
    result = replace(signature, parameters=parameters, return_type=return_type)
    object.__setattr__(result, "_binding", binding or get_method_binding(signature))
    return result

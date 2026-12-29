"""Immutable switches and input checks for static analysis.

Defines ``AnalysisOptions``, ``resolve_options``, ``get_standard_catalog``.
"""

from dataclasses import dataclass
from functools import lru_cache

from lclang.error import LanguageErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.stdlib.standard_types import get_standard_types
from lclang.lang.types import TypeSnapshot


@guard_constructor(LclValidationError, LanguageErrorCode.E56_INVALID_ANALYSIS_ARGUMENT)
@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisOptions:
    """Control one analysis without changing any runtime settings.

    :param include_standard_types: Make the standard type catalog visible before host bindings.
    :param strict_enums: Require a declared enum instead of its published string value.
    :param report_unknown_types: Include information diagnostics for missing type evidence.
    :raises LclValidationError: If a switch is not a Boolean.
    """

    include_standard_types: bool = True
    strict_enums: bool = True
    report_unknown_types: bool = False

    def __post_init__(self) -> None:
        """Validate flags without invoking user-defined truth tests.

        :raises LclValidationError: If any flag is not a Boolean.
        """
        flags = (self.include_standard_types, self.strict_enums, self.report_unknown_types)
        if any(type(flag) is not bool for flag in flags):
            raise LclValidationError(
                "analysis flags must be Boolean",
                code=LanguageErrorCode.E56_INVALID_ANALYSIS_ARGUMENT,
            )


def resolve_options(
    environment: TypeSnapshot | None, options: AnalysisOptions | None
) -> AnalysisOptions:
    """Check the two inputs shared by expression and configuration analysis.

    :param environment: Optional frozen catalog, never a live environment.
    :param options: Optional collection of policy switches.
    :returns: Validated options with defaults applied.
    :raises LclValidationError: If either input has the wrong type.
    """
    if (environment is not None and type(environment) is not TypeSnapshot) or (
        options is not None and type(options) is not AnalysisOptions
    ):
        raise LclValidationError(
            "expected frozen host types and analysis options",
            code=LanguageErrorCode.E56_INVALID_ANALYSIS_ARGUMENT,
        )
    return options or AnalysisOptions()


@lru_cache(maxsize=1)
def get_standard_catalog() -> TypeSnapshot:
    """Share one immutable standard catalog across independent analyses.

    :returns: Static declarations containing no user bindings or runtime objects.
    """
    return get_standard_types()

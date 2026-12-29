"""Resource ceilings for recursive configuration loading.

Defines ``ConfigLoadLimits``.
"""

from dataclasses import dataclass

from lclang.error import ConfigurationErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure


@guard_constructor(
    LclValidationError, ConfigurationErrorCode.E25_CONFIG_LIMIT_VALIDATION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class ConfigLoadLimits:
    """Bound source loading and expansion work.

    :param max_sources: Maximum distinct requested source paths.
    :param max_depth: Maximum recursive using depth including the root.
    :param max_characters: Maximum decoded characters across unique sources.
    :param max_declarations: Maximum declarations across unique sources.
    :param max_placements: Maximum documents expanded per call, including the
       root and repeated introductions. None leaves this count unrestricted.
    :raises LclValidationError: If a supplied ceiling is not a positive integer.

    .. note::
       Character and declaration counts cover unique parsed sources.
    """

    max_sources: int = 1_000
    max_depth: int = 100
    max_characters: int = 10_000_000
    max_declarations: int = 100_000
    max_placements: int | None = None

    @guard_failure(
        LclValidationError, ConfigurationErrorCode.E25_CONFIG_LIMIT_VALIDATION_NATIVE_FAILURE
    )
    def __post_init__(self) -> None:
        """Reject booleans, non-integers, and non-positive ceilings.

        :returns: ``None``.
        :raises LclValidationError: If any ceiling is not a positive integer.

        .. note::
           Booleans are excluded despite inheriting from :class:`int`.
        """
        values: tuple[int, ...] = (
            self.max_sources,
            self.max_depth,
            self.max_characters,
            self.max_declarations,
        )
        if self.max_placements is not None:
            values += (self.max_placements,)
        if any(type(value) is not int or value <= 0 for value in values):
            raise LclValidationError(
                "config load limits must be positive integers",
                code=ConfigurationErrorCode.E25_CONFIG_LOAD_LIMITS_MUST_BE_POSITIVE_INTEGERS,
            )

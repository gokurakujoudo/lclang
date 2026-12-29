"""Shared validation and immutable declaration snapshots.

Defines ``make_setting_error``, ``mapping``, ``fields``, ``freeze``, ``level``,
``boolean``, ``positive``, ``names``.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import cast

from lclang.error import LclLoggerError, LoggerErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_failure


def make_setting_error(path: str, detail: str, *, code: LoggerErrorCode) -> LclValidationError:
    """Keep the setting address separate from the explanation shown to readers.

    :param path: Qualified name of the invalid field.
    :param detail: Description of the rejected value or missing setting.
    :param code: Stable failure category chosen by the validator.
    :returns: Validation error carrying the original field path.
    """
    error = LclValidationError(f"{path}: {detail}", code=code)
    error.field_path = path
    return error


@guard_failure(LclLoggerError, LoggerErrorCode.E12_LOGGER_CONFIGURATION_VALIDATION_NATIVE_FAILURE)
def mapping(value: object, path: str) -> dict[str, object]:
    """Copy a string-keyed mapping.

    :param value: Candidate mapping.
    :param path: Diagnostic configuration path.
    :returns: Detached dictionary.
    :raises LclValidationError: If the mapping or keys have incompatible types.
    """
    if not isinstance(value, Mapping) or any(
        not isinstance(key, str) for key in cast(Mapping[object, object], value)
    ):
        raise make_setting_error(
            path,
            "expected a string-keyed mapping",
            code=LoggerErrorCode.E12_LOGGER_CONFIGURATION_REQUIRES_STRING_KEYS,
        )
    return dict(cast(Mapping[str, object], value))


@guard_failure(LclLoggerError, LoggerErrorCode.E12_LOGGER_CONFIGURATION_VALIDATION_NATIVE_FAILURE)
def fields(value: object, allowed: set[str], path: str) -> dict[str, object]:
    """Reject unknown fields in a declaration.

    :param value: Candidate mapping.
    :param allowed: Unitless permitted field names from the configuration schema.
    :param path: Diagnostic configuration path.
    :returns: Detached declaration.
    :raises LclValidationError: If any field is unknown.
    """
    result = mapping(value, path)
    unknown = result.keys() - allowed
    if unknown:
        raise make_setting_error(
            f"{path}.{sorted(unknown)[0]}",
            "unknown logger field",
            code=LoggerErrorCode.E12_UNKNOWN_LOGGER_CONFIGURATION_FIELD,
        )
    return result


@guard_failure(LclLoggerError, LoggerErrorCode.E12_LOGGER_CONFIGURATION_VALIDATION_NATIVE_FAILURE)
def freeze(value: object, path: str) -> Mapping[str, object]:
    """Detach nested configuration containers without copying streams.

    :param value: Validated declaration.
    :param path: Qualified path for nested mapping failures.
    :returns: Read-only declaration retaining absent fields.
    :raises LclValidationError: If a nested declaration has a non-string key.
    """
    return MappingProxyType(
        {
            key: (
                freeze(cast(Mapping[object, object], item), f"{path}.{key}")
                if isinstance(item, Mapping)
                else (
                    tuple(cast(list[object] | tuple[object, ...], item))
                    if isinstance(item, (list, tuple))
                    else item
                )
            )
            for key, item in mapping(value, path).items()
        }
    )


@guard_failure(LclLoggerError, LoggerErrorCode.E12_LOGGER_CONFIGURATION_VALIDATION_NATIVE_FAILURE)
def level(value: object, path: str) -> int:
    """Resolve standard level names or nonnegative integer levels.

    :param value: Level name or integer.
    :param path: Diagnostic configuration path.
    :returns: Numeric logging severity, in stdlib level units.
    :raises LclValidationError: If the level is invalid.
    """
    if isinstance(value, str):
        value = logging.getLevelNamesMapping().get(value.upper())
    if type(value) is not int or value < 0:
        raise make_setting_error(
            path,
            "expected a logging level",
            code=LoggerErrorCode.E12_INVALID_LOGGING_LEVEL,
        )
    return value


@guard_failure(LclLoggerError, LoggerErrorCode.E12_LOGGER_CONFIGURATION_VALIDATION_NATIVE_FAILURE)
def boolean(value: object, path: str) -> bool:
    """Require an actual Boolean rather than coercing strings.

    :param value: Candidate flag.
    :param path: Diagnostic configuration path.
    :returns: Validated flag.
    :raises LclValidationError: If the value is not Boolean.
    """
    if not isinstance(value, bool):
        raise make_setting_error(
            path,
            "expected bool (use LCL[False] in CLI overrides)",
            code=LoggerErrorCode.E12_LOGGER_FLAG_MUST_BE_BOOLEAN,
        )
    return value


@guard_failure(LclLoggerError, LoggerErrorCode.E12_LOGGER_CONFIGURATION_VALIDATION_NATIVE_FAILURE)
def positive(value: object, path: str) -> float:
    """Require a finite positive duration.

    :param value: Seconds supplied as a number.
    :param path: Diagnostic configuration path.
    :returns: Positive seconds.
    :raises LclValidationError: If the duration is invalid.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise make_setting_error(
            path,
            "expected positive seconds",
            code=LoggerErrorCode.E12_LOGGER_DURATION_MUST_BE_POSITIVE_SECONDS,
        )
    if not math.isfinite(value) or value <= 0:
        raise make_setting_error(
            path,
            "expected positive seconds",
            code=LoggerErrorCode.E12_LOGGER_DURATION_MUST_BE_POSITIVE_SECONDS,
        )
    return float(value)


@guard_failure(LclLoggerError, LoggerErrorCode.E12_LOGGER_CONFIGURATION_VALIDATION_NATIVE_FAILURE)
def names(value: object, path: str) -> tuple[str, ...]:
    """Validate logger name collections.

    :param value: List or tuple of names.
    :param path: Diagnostic configuration path.
    :returns: Immutable logger names.
    :raises LclValidationError: If the container or a name is invalid.
    """
    if not isinstance(value, (list, tuple)) or any(
        not isinstance(item, str) or not item
        for item in cast(list[object] | tuple[object, ...], value)
    ):
        raise make_setting_error(
            path,
            "expected nonempty logger names in a list or tuple",
            code=LoggerErrorCode.E12_LOGGER_NAMES_REQUIRE_NONEMPTY_TEXT_SEQUENCE,
        )
    return tuple(cast(list[str] | tuple[str, ...], value))

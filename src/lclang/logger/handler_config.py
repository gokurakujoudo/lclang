"""Immutable public logger declarations preserving explicit field presence.

Defines ``is_logger_setting``, ``merge_fields``, ``LoggerHandlerConfig``, ``handler_config``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from lclang.error import LclLoggerError, LoggerErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.logger.config_validation import (
    boolean,
    fields,
    freeze,
    level,
    make_setting_error,
    mapping,
    names,
)
from lclang.logger.rotation_policy import ROTATION_FIELDS
from lclang.logger.sink_config import (
    CONSOLE_FIELDS,
    FILE_FIELDS,
    ConsoleConfig,
    FileConfig,
    console_config,
    file_config,
)
from lclang.logger.traceback_policy import validate_traceback_style

# Unitless format and takeover names follow the logger reference and CLI diagnostic layout.
DEFAULT_FORMAT = (
    "%(asctime)s | %(levelname)-5s | %(threadName)s(%(process)d) | "
    "%(name)s | %(lclang_source_file)s:%(lineno)d:%(funcName)s | %(message)s"
)
DEFAULT_TAKEOVER = ("uvicorn", "uvicorn.error", "uvicorn.access")
# Default verbose layout retains event identity while omitting implementation locations.
VERBOSE_FORMAT = "%(asctime)s | %(levelname)-5s | %(threadName)s(%(process)d) | %(message)s"
# Business event layout follows the workflow reference: application locations
# identify the producer while task metadata supplies the execution identity.
EVENT_FORMAT = (
    "%(asctime)s | %(levelname)-5s | %(threadName)s(%(process)d) | "
    "%(lclang_source_file)s:%(lineno)d:%(funcName)s | %(message)s"
)
CONFIG_FIELDS = {
    "level",
    "format",
    "console",
    "file",
    "takeover_loggers",
    "capture_warnings",
    "timezone",
    "traceback_style",
}


@guard_failure(LclLoggerError, LoggerErrorCode.E11_LOGGER_CONFIGURATION_NATIVE_FAILURE)
def is_logger_setting(path: str) -> bool:
    """Recognize a leaf using the same field sets as the declaration validators.

    :param path: Dotted path relative to the logger namespace.
    :returns: Whether the path identifies a supported setting.
    """
    parts = path.split(".")
    if parts[0] == "console":
        return len(parts) == 2 and parts[1] in CONSOLE_FIELDS
    if parts[0] == "file":
        if len(parts) < 3 or not parts[1].isidentifier():
            return False
        if parts[2] == "rotation":
            return len(parts) == 4 and parts[3] in ROTATION_FIELDS
        return len(parts) == 3 and parts[2] in FILE_FIELDS
    return len(parts) == 1 and path in CONFIG_FIELDS


@guard_failure(LclLoggerError, LoggerErrorCode.E11_LOGGER_CONFIGURATION_NATIVE_FAILURE)
def merge_fields(
    defaults: Mapping[str, object], explicit: Mapping[str, object], path: str
) -> dict[str, object]:
    """Fill absent leaf fields, including rotation fields, from a template.

    :param defaults: Lower-priority declaration.
    :param explicit: Higher-priority declaration preserving absent fields.
    :param path: Qualified sink path used to locate invalid rotation declarations.
    :returns: Detached merged fields.
    """
    result = dict(defaults)
    for key, value in explicit.items():
        if key == "rotation":
            result[key] = {
                **mapping(result.get(key, {}), "logger.file.default.rotation"),
                **mapping(value, f"{path}.rotation"),
            }
        else:
            result[key] = value
    return result


@guard_constructor(LclValidationError, LoggerErrorCode.E11_LOGGER_CONFIGURATION_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class LoggerHandlerConfig:
    """Declare process-wide output without losing template inheritance.

    :param level: Global minimum severity; NOTSET admits all normal levels.
    :param format: Shared percent-style format; timestamps and prefix are formatter-owned.
    :param console: Borrowed console declaration, enabled on stderr by default.
    :param file: Named file declarations; default supplies absent fields only.
    :param takeover_loggers: Logger names whose handlers and levels are temporarily replaced.
    :param capture_warnings: Whether to redirect warnings during the scope.
    :param timezone: Log timestamp policy, local with numeric offset or utc with Z.
    :param traceback_style: Compact language-frame filtering or full Python stacks.
    """

    level: int | str = logging.NOTSET
    format: str = DEFAULT_FORMAT
    console: Mapping[str, object] = field(default_factory=dict[str, object])
    file: Mapping[str, object] = field(default_factory=dict[str, object])
    takeover_loggers: tuple[str, ...] = DEFAULT_TAKEOVER
    capture_warnings: bool = False
    timezone: Literal["local", "utc"] = "local"
    traceback_style: Literal["compact", "full"] = "compact"

    @guard_failure(LclValidationError, LoggerErrorCode.E11_LOGGER_CONFIGURATION_NATIVE_FAILURE)
    def __post_init__(self) -> None:
        """Freeze declaration containers and validate all effective sinks.

        :raises LclValidationError: If a format or declaration has an invalid type.
        :raises LclValidationError: If sink names or policies are invalid.
        """
        validate_traceback_style(self.traceback_style)
        if not isinstance(self.timezone, str):
            raise make_setting_error(
                "logger.timezone",
                "expected text",
                code=LoggerErrorCode.E11_LOGGER_TIMEZONE_EXPECTED_TEXT,
            )
        if self.timezone not in ("local", "utc"):
            raise make_setting_error(
                "logger.timezone",
                "expected local or utc",
                code=LoggerErrorCode.E11_LOGGER_TIMEZONE_EXPECTED_LOCAL_OR_UTC,
            )
        if not isinstance(self.format, str):
            raise make_setting_error(
                "logger.format",
                "expected text",
                code=LoggerErrorCode.E11_LOGGER_FORMAT_EXPECTED_TEXT,
            )
        try:
            logging.Formatter(self.format)
        except (ValueError, LclValidationError) as error:
            raise make_setting_error(
                "logger.format", str(error), code=LoggerErrorCode.E11_LOGGER_FORMAT
            ) from error
        object.__setattr__(self, "level", level(self.level, "logger.level"))
        object.__setattr__(self, "console", freeze(self.console, "logger.console"))
        object.__setattr__(self, "file", freeze(self.file, "logger.file"))
        object.__setattr__(
            self, "takeover_loggers", names(self.takeover_loggers, "logger.takeover_loggers")
        )
        boolean(self.capture_warnings, "logger.capture_warnings")
        self.resolved_console()
        self.resolved_files()

    @guard_failure(LclLoggerError, LoggerErrorCode.E11_LOGGER_CONFIGURATION_NATIVE_FAILURE)
    def resolved_console(self) -> ConsoleConfig:
        """Resolve the console without mutating the declaration.

        :returns: Complete console configuration.
        """
        return console_config(self.console)

    @guard_failure(LclLoggerError, LoggerErrorCode.E11_LOGGER_CONFIGURATION_NATIVE_FAILURE)
    def resolved_files(self) -> dict[str, FileConfig]:
        """Resolve file templates after all input sources have been layered.

        :returns: Concrete sinks, excluding the default template.
        :raises LclValidationError: If a sink identifier is invalid.
        """
        defaults = mapping(self.file.get("default", {}), "logger.file.default")
        file_config("default", defaults, template=True)
        result: dict[str, FileConfig] = {}
        for name, value in self.file.items():
            if not name.isidentifier():
                raise make_setting_error(
                    f"logger.file.{name}",
                    "expected sink identifier",
                    code=LoggerErrorCode.E11_LOGGER_FILE_SINK_IDENTIFIER_TYPE,
                )
            if name != "default":
                path = f"logger.file.{name}"
                result[name] = file_config(name, merge_fields(defaults, mapping(value, path), path))
        return result


@guard_failure(LclLoggerError, LoggerErrorCode.E11_LOGGER_CONFIGURATION_NATIVE_FAILURE)
def handler_config(value: LoggerHandlerConfig | Mapping[str, object]) -> LoggerHandlerConfig:
    """Accept either a validated object or the public mapping shape.

    :param value: Handler configuration.
    :returns: Immutable validated configuration.
    """
    if isinstance(value, LoggerHandlerConfig):
        return value
    data = fields(value, CONFIG_FIELDS, "logger")
    return LoggerHandlerConfig(**data)  # type: ignore[arg-type]

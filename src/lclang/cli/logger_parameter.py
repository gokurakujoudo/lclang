"""Recognize CLI logger parameters and flatten entry-point defaults.

Defines ``logger_parameter``, ``logger_definitions``, ``collect_borrowed_console_values``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields
from typing import cast

from lclang.error import CliErrorCode, LclCliError
from lclang.error.operation_guard import guard_failure
from lclang.lang.ast import LclAstNode, LclConstant
from lclang.logger import LoggerHandlerConfig
from lclang.logger.handler_config import is_logger_setting


@guard_failure(LclCliError, CliErrorCode.E43_CLI_LOGGER_RESOLUTION_NATIVE_FAILURE)
def logger_parameter(name: str) -> bool:
    """Recognize valid framework logger leaf names without accepting arbitrary prefixes.

    :param name: Full qualified parameter name.
    :returns: Whether the name belongs to the public logger schema.
    """
    namespace, _, path = name.partition(".")
    return namespace == "logger" and is_logger_setting(path)


@guard_failure(LclCliError, CliErrorCode.E43_CLI_LOGGER_RESOLUTION_NATIVE_FAILURE)
def logger_definitions(config: LoggerHandlerConfig) -> dict[str, LclAstNode]:
    """Flatten declared defaults while retaining absent sink fields for inheritance.

    :param config: Entry-point logging defaults.
    :returns: Qualified constant definitions for the defaults Frame.
    """
    result: dict[str, LclAstNode] = {}

    def flatten(path: str, value: object) -> None:
        """Expose nested dictionaries as qualified leaves.

        :param path: Qualified field prefix.
        :param value: Frozen configuration field or mapping.
        """
        if isinstance(value, Mapping):
            for key, item in cast(Mapping[object, object], value).items():
                flatten(f"{path}.{key}", item)
            if not value and path.startswith("logger.file."):
                result[path] = LclConstant(value={})
        else:
            result[path] = LclConstant(value=value)

    for item in fields(config):
        flatten(f"logger.{item.name}", getattr(config, item.name))
    return result


@guard_failure(LclCliError, CliErrorCode.E43_CLI_LOGGER_RESOLUTION_NATIVE_FAILURE)
def collect_borrowed_console_values(
    defaults: Mapping[str, LclAstNode], effective: Mapping[str, LclAstNode]
) -> dict[str, object]:
    """Retain a winning framework console object as a borrowed host binding.

    :param defaults: Framework and command default definitions.
    :param effective: Final definitions after file and invocation composition.
    :returns: Borrowed stream binding when its default wins, otherwise an empty mapping.
    :raises LclCliError: If native mapping access fails during default selection.
    """
    name = "logger.console.stream"
    node = defaults.get(name)
    if (
        isinstance(node, LclConstant)
        and not isinstance(node.value, str)
        and effective.get(name) is node
    ):
        return {name: node.value}
    return {}

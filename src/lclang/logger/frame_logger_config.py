"""Resolve scoped Frame settings into standalone logger configuration.

Defines ``proxy_values``, ``verbose_config``, ``resolve_logger_config``, ``logger_source``.
"""

from __future__ import annotations

import logging
from copy import copy
from dataclasses import replace
from typing import cast

from lclang.error import LclError, LclLoggerError, LoggerErrorCode
from lclang.error.exception_base import LclValidationError
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.error.operation_guard import guard_async_failure, guard_failure
from lclang.lang.runtime import Frame
from lclang.lang.runtime.frame.binding_lookup import find_scoped_binding
from lclang.lang.runtime.frame.scoped_proxy import FrameProxy
from lclang.logger.config_validation import level, mapping
from lclang.logger.handler_config import LoggerHandlerConfig, handler_config


@guard_async_failure(LclLoggerError, LoggerErrorCode.E13_FRAME_LOGGER_CONFIGURATION_NATIVE_FAILURE)
async def proxy_values(proxy: FrameProxy) -> dict[str, object]:
    """Resolve only the effective logger subtree and its necessary dependencies.

    :param proxy: Logger or nested configuration proxy.
    :returns: Plain nested values suitable for core validation.
    :raises LclValidationError: If a leaf expression fails, annotated with its field path.
    """
    values: dict[str, object] = {}
    for name in await proxy.field_names():
        try:
            value = await proxy.get(name)
        except Exception as error:
            if not is_ordinary_failure(error):
                raise
            path = ".".join((*proxy.path, name))
            code = (
                error.code
                if isinstance(error, LclError)
                else LoggerErrorCode.E13_CANNOT_RESOLVE_LOGGER_SETTING
            )
            if isinstance(error, ExceptionGroup):
                failure = wrap_failure(
                    cast(ExceptionGroup[Exception], error),
                    LclValidationError,
                    code,
                )
                failure.add_note(f"logger setting {path}")
                raise failure from failure.__cause__
            invalid = LclValidationError(f"cannot resolve logger setting {path!r}", code=code)
            invalid.field_path = path
            raise invalid from error
        values[name] = await proxy_values(value) if isinstance(value, FrameProxy) else value
    return values


@guard_failure(LclLoggerError, LoggerErrorCode.E13_FRAME_LOGGER_CONFIGURATION_NATIVE_FAILURE)
def verbose_config(config: LoggerHandlerConfig) -> LoggerHandlerConfig:
    """Lower output thresholds without changing sink ownership or source filters.

    :param config: Fully validated configured outputs.
    :returns: Fresh configuration with DEBUG admission or a lower existing level.
    """
    console = dict(config.console)
    resolved = config.resolved_console()
    if resolved.enabled and resolved.level > logging.DEBUG:
        console["level"] = logging.DEBUG
    files = dict(config.file)
    for name, sink in config.resolved_files().items():
        if sink.enabled and sink.level > logging.DEBUG:
            files[name] = {
                **mapping(files[name], f"logger.file.{name}"),
                "level": logging.DEBUG,
            }
    return replace(
        config,
        level=min(level(config.level, "logger.level"), logging.DEBUG),
        console=console,
        file=files,
    )


@guard_async_failure(LclLoggerError, LoggerErrorCode.E13_FRAME_LOGGER_CONFIGURATION_NATIVE_FAILURE)
async def resolve_logger_config(frame: Frame, verbose: bool = False) -> LoggerHandlerConfig:
    """Materialize layered logger fields once before any sinks are initialized.

    :param frame: Caller-owned Frame containing scoped logger fields and dependencies.
    :param verbose: Whether to force DEBUG for enabled outputs.
    :returns: Validated settings, using handler defaults when the namespace is absent.
    :raises LclValidationError: If the namespace is not a FrameProxy or a field type is invalid.
    :raises LclValidationError: If a field value is invalid or a leaf expression fails.
    :raises LclError: If resolving the logger namespace fails.
    :raises LclLoggerError: If native configuration resolution fails.

    .. note::
       Only logger fields and their dependencies are evaluated. The caller owns
       the Frame and handler scope; resolution neither starts sinks nor closes resources.
    """
    missing = object()
    proxy = await frame.get("logger", fallback=missing)
    if proxy is missing:
        values = {}
    elif isinstance(proxy, FrameProxy):
        values = await proxy_values(proxy)
    else:
        invalid = LclValidationError(
            "logger must remain a FrameProxy configuration namespace",
            code=LoggerErrorCode.E13_LOGGER_MUST_REMAIN_A_FRAMEPROXY_CONFIGURATION_NAMESPACE,
        )
        invalid.field_path = "logger"
        raise invalid
    try:
        config = handler_config(values)
    except LclValidationError as error:
        path = error.field_path or "logger"
        failure = copy(error)
        failure.args = (f"{error.message} (source: {logger_source(frame, path)})",)
        raise failure from error.__cause__
    return verbose_config(config) if verbose else config


@guard_failure(LclLoggerError, LoggerErrorCode.E13_FRAME_LOGGER_CONFIGURATION_NATIVE_FAILURE)
def logger_source(frame: Frame, path: str) -> str:
    """Locate source metadata without evaluating the invalid field again.

    :param frame: Application configuration hierarchy.
    :param path: Qualified field reported by core validation.
    :returns: Source location or nearest owning layer for absent required fields.
    """
    owner, _ = find_scoped_binding(frame, path)
    parts = path.split(".")
    if owner is None and len(parts) >= 4 and parts[:2] == ["logger", "file"]:
        inherited = ".".join((*parts[:2], "default", *parts[3:]))
        inherited_owner, _ = find_scoped_binding(frame, inherited)
        if inherited_owner is not None:
            owner, path = inherited_owner, inherited
    while owner is None and "." in path:
        path = path.rpartition(".")[0]
        owner, _ = find_scoped_binding(frame, path)
    if owner is None:
        return str(frame.module.name)
    definition = owner.module.definitions.get(path)
    if definition is None:
        return str(owner.module.name)
    span = definition.span
    return f"{owner.module.name}, {span.origin.name}:{span.start.line}:{span.start.column}"

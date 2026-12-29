"""Public Frame configuration resolution without a CLI invocation."""

import logging
from copy import copy
from io import StringIO
from unittest.mock import patch

import pytest

from lclang.error import LclValidationError
from lclang.lang import define_frame, define_module
from lclang.lang.runtime import Frame
from lclang.lang.runtime.frame.scoped_proxy import FrameProxy
from lclang.logger import (
    ConsoleConfig,
    FileConfig,
    Logger,
    LoggerHandlerConfig,
    LoggerRuntime,
    RotationConfig,
    RuntimeMetrics,
    SinkMetrics,
    resolve_logger_config,
    use_logger,
    use_logger_handler,
)
from lclang.logger.frame_logger_config import logger_source, verbose_config


@pytest.mark.asyncio
async def test_leaf_validation_keeps_path_and_native_control_flow() -> None:
    """The logger annotates ordinary errors and preserves stop signals by identity."""
    async with define_frame(define_module("bad", {"logger.level": '"INFO"'})) as frame:
        signal = StopAsyncIteration()
        with (
            patch.object(FrameProxy, "get", side_effect=signal),
            pytest.raises(StopAsyncIteration) as stopped,
        ):
            await resolve_logger_config(frame)
        assert stopped.value is signal
        cause = ValueError("invalid value")
        with (
            patch.object(FrameProxy, "get", side_effect=cause),
            pytest.raises(LclValidationError) as caught,
        ):
            await resolve_logger_config(frame)
        assert caught.value.field_path == "logger.level"
        assert caught.value.__cause__ is cause


def test_verbose_changes_thresholds_without_rebuilding_other_policies() -> None:
    """Borrowed streams and disabled sinks retain their original settings."""
    stream = StringIO()
    config = LoggerHandlerConfig(
        level="ERROR",
        timezone="utc",
        traceback_style="full",
        capture_warnings=True,
        takeover_loggers=("service",),
        console={"stream": stream, "level": "WARNING"},
        file={"default": {"enabled": False}, "audit": {"level": "ERROR"}},
    )
    with patch.object(
        LoggerHandlerConfig,
        "resolved_console",
        autospec=True,
        side_effect=LoggerHandlerConfig.resolved_console,
    ) as resolve:
        verbose = verbose_config(config)
    assert sum(call.args[0] is config for call in resolve.call_args_list) == 1
    assert verbose.resolved_console().stream is stream
    assert verbose.level == verbose.resolved_console().level == logging.DEBUG
    assert verbose.timezone == "utc" and verbose.traceback_style == "full"
    assert verbose.capture_warnings and verbose.takeover_loggers == ("service",)
    assert not verbose.resolved_files()["audit"].enabled
    assert verbose.resolved_files()["audit"].level == logging.ERROR
    assert config.level == logging.ERROR and config.resolved_console().level == logging.WARNING


def test_verbose_preserves_explicit_and_inherited_low_thresholds() -> None:
    """An already verbose sink needs no local override of its template."""
    config = LoggerHandlerConfig(
        console={"level": "DEBUG"},
        file={"default": {"directory": "unused", "level": "NOTSET"}, "service": {}},
    )
    verbose = verbose_config(config)
    assert verbose.file["service"] == {}
    assert verbose.console == config.console
    assert verbose.resolved_files()["service"].level == logging.NOTSET


@pytest.mark.parametrize(
    "files",
    [
        {"app": {"rotation": 42}},
        {"app": {"rotation": {1: "mode"}}},
    ],
)
def test_invalid_nested_logger_settings_have_their_complete_path(files: dict[str, object]) -> None:
    """A malformed nested mapping retains the sink and namespace."""
    with pytest.raises(LclValidationError) as caught:
        LoggerHandlerConfig(file=files)
    assert caught.value.field_path == "logger.file.app.rotation"
    assert copy(caught.value).field_path == caught.value.field_path
    assert copy(LclValidationError("generic")).field_path is None


@pytest.mark.asyncio
async def test_source_lookup_uses_the_field_even_when_message_changes() -> None:
    """A changed explanation cannot redirect lookup to another declaration."""
    with pytest.raises(LclValidationError) as caught:
        LoggerHandlerConfig(file={"audit": {"enabled": False, "encoding": "no-such-codec"}})
    error = caught.value
    assert error.field_path == "logger.file.audit.encoding"
    assert isinstance(error.__cause__, LookupError)
    error.args = ("new wording: no field prefix",)
    async with (
        define_frame(define_module("parent", {"logger.file.audit.encoding": '"utf-8"'})) as parent,
        parent.derive(define_module("child", {"logger.level": '"INFO"'})) as child,
    ):
        with (
            patch("lclang.logger.frame_logger_config.handler_config", side_effect=error),
            pytest.raises(LclValidationError, match="new wording.*parent") as located,
        ):
            await resolve_logger_config(child)
    assert located.value.field_path == error.field_path
    assert located.value.__cause__ is error.__cause__
    assert located.value.code == error.code


@pytest.mark.asyncio
@pytest.mark.parametrize("verbose", [False, True])
async def test_absent_namespace_uses_handler_defaults(verbose: bool) -> None:
    """Unrelated definitions stay lazy while missing logging uses normal defaults."""
    async with define_frame(define_module("application", {"unused": "1 / 0"})) as frame:
        config = await resolve_logger_config(frame, verbose)
        assert isinstance(config, LoggerHandlerConfig)
        assert config.level == logging.NOTSET
        assert config.resolved_console().level == (logging.DEBUG if verbose else logging.INFO)
        assert config.resolved_files() == {}
        assert await frame.get("logger", fallback="absent") == "absent"


@pytest.mark.asyncio
async def test_public_types_and_layered_configuration() -> None:
    """Host overrides, inherited policies and scope results use public types."""
    stream = StringIO()
    module = define_module(
        "application",
        {
            "logger.console.level": '"WARNING"',
            "logger.file.default.enabled": "False",
            "logger.file.audit.filename": 'f"{service}.log"',
            "logger.file.audit.rotation.mode": '"time"',
            "logger.file.audit.rotation.interval": '"1h"',
            "unused": "1 / 0",
        },
    )
    async with (
        define_frame(module, preset={"service": "catalog"}) as parent,
        parent.derive(
            define_module("overrides", {}),
            values={"logger.console.level": "INFO", "logger.console.stream": stream},
        ) as frame,
    ):
        config = await resolve_logger_config(frame)
        console: ConsoleConfig = config.resolved_console()
        sink: FileConfig = config.resolved_files()["audit"]
        rotation: RotationConfig = sink.rotation
        assert isinstance(console, ConsoleConfig) and console.level == logging.INFO
        assert isinstance(sink, FileConfig) and not sink.enabled
        assert sink.filename == "catalog.log"
        assert isinstance(rotation, RotationConfig) and rotation.seconds == 3600
    async with use_logger_handler(config) as runtime:
        assert isinstance(runtime, LoggerRuntime)
        logger: Logger = await use_logger("application")
        assert isinstance(logger, Logger)
        logger.info("ready")
    metrics: RuntimeMetrics = runtime.metrics
    assert isinstance(metrics, RuntimeMetrics) and metrics.records_written == 1
    assert isinstance(metrics.sinks["console"], SinkMetrics)
    assert "ready" in stream.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["None", "{}", "1 / 0"])
async def test_present_namespace_is_never_treated_as_absent(source: str) -> None:
    """Defaults do not hide malformed or failing logger definitions."""
    from lclang.error import LclEvaluationError

    async with define_frame(define_module("bad", {"logger": source})) as frame:
        with pytest.raises((LclValidationError, LclEvaluationError)):
            await resolve_logger_config(frame)


@pytest.mark.asyncio
async def test_invalid_logger_namespace_and_expression_report_paths() -> None:
    """Scalar replacement and failing configuration expressions fail before entry."""
    async with define_frame(define_module("bad", {"logger": "1"})) as frame:
        with pytest.raises(LclValidationError, match="FrameProxy") as caught:
            await resolve_logger_config(frame)
        assert caught.value.field_path == "logger"
    async with define_frame(define_module("bad", {"logger.console.level": "1 / 0"})) as frame:
        with pytest.raises(LclValidationError, match="logger.console.level") as caught:
            await resolve_logger_config(frame)
        assert caught.value.field_path == "logger.console.level"


def test_verbose_preserves_disabled_console_level() -> None:
    """Disabled sinks keep their original policy under a verbose invocation."""
    config = LoggerHandlerConfig(console={"enabled": False, "level": "ERROR"})
    assert verbose_config(config).resolved_console().level == logging.ERROR


@pytest.mark.asyncio
async def test_invalid_fields_include_defining_source() -> None:
    """Validation attaches source information without evaluating unrelated bindings."""
    async with define_frame(define_module("bad_settings", {"logger.level": '"NOPE"'})) as frame:
        with pytest.raises(LclValidationError, match="logger.level.*bad_settings"):
            await resolve_logger_config(frame)
    async with Frame(define_module("override_layer", {}), values={"logger.level": "NOPE"}) as frame:
        with pytest.raises(LclValidationError, match="logger.level.*override_layer"):
            await resolve_logger_config(frame)


@pytest.mark.asyncio
async def test_source_for_absent_and_inherited_fields() -> None:
    """Missing requirements name their layer; inherited failures point at the template."""
    async with define_frame(define_module("empty_layer", {})) as frame:
        assert logger_source(frame, "logger.level") == "empty_layer"
    async with define_frame(define_module("partial", {"logger.file.app.enabled": "True"})) as frame:
        with pytest.raises(LclValidationError, match="logger.file.app.directory.*partial"):
            await resolve_logger_config(frame)
    async with (
        define_frame(
            define_module("template", {"logger.file.default.rotation.align": "True"})
        ) as base,
        base.derive(
            define_module(
                "sink",
                {
                    "logger.file.app.enabled": "False",
                    "logger.file.app.rotation.interval": '"2h"',
                },
            )
        ) as frame,
    ):
        with pytest.raises(LclValidationError, match="logger.file.app.rotation.align.*template"):
            await resolve_logger_config(frame)

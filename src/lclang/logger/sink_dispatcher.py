"""Single-threaded sink dispatch, timer scheduling, and error isolation.

Defines ``Dispatcher``.
"""

from __future__ import annotations

import logging
import sys
import time
from contextlib import suppress
from queue import Empty, SimpleQueue
from threading import Event

from lclang.error import LclLoggerError, LoggerErrorCode
from lclang.error.diagnostic_rendering import render_failure
from lclang.error.exception_base import LclValidationError
from lclang.error.native_wrap import is_ordinary_failure, wrap_failure
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.logger.console_sink import ConsoleSink
from lclang.logger.file_sink import FileSink
from lclang.logger.handler_config import LoggerHandlerConfig
from lclang.logger.logging_metrics import Counters, SinkMetrics
from lclang.logger.record_formatter import RecordFormatter


@guard_constructor(LclValidationError, LoggerErrorCode.E35_SINK_DISPATCH_NATIVE_FAILURE)
class Dispatcher:
    """Run all output operations in one dedicated thread."""

    def __init__(
        self,
        config: LoggerHandlerConfig,
        queue: SimpleQueue[logging.LogRecord | None],
        counters: Counters,
    ) -> None:
        """Attach queue and configuration without performing output.

        :param config: Validated process configuration.
        :param queue: Process-local record queue; None is the shutdown sentinel.
        :param counters: Shared diagnostics.
        """
        self.config, self.queue, self.counters = config, queue, counters
        self.ready = Event()
        self.startup_error: BaseException | None = None
        self.sinks: list[ConsoleSink | FileSink] = []

    @guard_failure(LclLoggerError, LoggerErrorCode.E35_SINK_DISPATCH_NATIVE_FAILURE)
    def report(self, sink: ConsoleSink | FileSink, error: BaseException) -> None:
        """Count an output failure without recursively using logging.

        :param sink: Failed output.
        :param error: Original writer exception.
        """
        self.counters.add("writer_errors", sink.key)
        self.counters.add("writer_errors")
        with suppress(Exception):
            if sys.__stderr__ is not None:
                failure = (
                    wrap_failure(error, LclLoggerError, LoggerErrorCode.E35_WRITE_FAILURE)
                    if is_ordinary_failure(error)
                    else error
                )
                diagnostic = render_failure(failure, action=f"writing log sink {sink.key!r}")
                sys.__stderr__.write(diagnostic + "\n")

    @guard_failure(LclLoggerError, LoggerErrorCode.E35_SINK_DISPATCH_NATIVE_FAILURE)
    def initialize(self) -> None:
        """Create all enabled sinks before producer admission begins."""
        formatter = RecordFormatter(
            self.config.format,
            timezone=self.config.timezone,
            traceback_style=self.config.traceback_style,
        )
        console = self.config.resolved_console()
        if console.enabled:
            self.sinks.append(ConsoleSink(console, formatter))
        for name, config in self.config.resolved_files().items():
            if config.enabled:
                self.sinks.append(FileSink(name, config, formatter, self.counters))
        with self.counters.lock:
            for sink in self.sinks:
                self.counters.sinks.setdefault(sink.key, SinkMetrics())

    @guard_failure(LclLoggerError, LoggerErrorCode.E35_SINK_DISPATCH_NATIVE_FAILURE)
    def fail(self, sink: ConsoleSink | FileSink, error: Exception) -> None:
        """Retire failed file streams and isolate secondary close errors.

        :param sink: Failed output.
        :param error: Primary output failure.
        """
        self.report(sink, error)
        if isinstance(sink, FileSink):
            try:
                sink.close()
            except Exception as close_error:
                self.report(sink, close_error)

    @guard_failure(LclLoggerError, LoggerErrorCode.E35_SINK_DISPATCH_NATIVE_FAILURE)
    def dispatch(self, record: logging.LogRecord) -> None:
        """Write independently to every matching sink.

        :param record: Queue-owned event.
        """
        written = False
        failed = False
        for sink in self.sinks:
            try:
                if sink.accepts(record):
                    self.counters.add("records_enqueued", sink.key)
                    sink.write(record)
                    self.counters.add("records_written", sink.key)
                    written = True
            except Exception as error:
                failed = True
                self.fail(sink, error)
        if written:
            self.counters.add("records_written")
        elif failed:
            self.counters.add("records_failed")
        else:
            self.counters.add("records_filtered")

    @guard_failure(LclLoggerError, LoggerErrorCode.E35_SINK_DISPATCH_NATIVE_FAILURE)
    def timers(self) -> float:
        """Process timers between records to avoid busy-queue starvation.

        :returns: Seconds until the next timer, capped to observe wall-clock changes.
        """
        monotonic, wall = time.monotonic(), time.time()
        timeout = 1.0
        for sink in self.sinks:
            if isinstance(sink, FileSink):
                try:
                    sink.process_timers(monotonic, wall)
                except Exception as error:
                    self.fail(sink, error)
                timeout = min(timeout, sink.timeout(monotonic, wall))
        return timeout

    @guard_failure(LclLoggerError, LoggerErrorCode.E35_SINK_DISPATCH_NATIVE_FAILURE)
    def run(self) -> None:
        """Initialize, drain through the sentinel, and retire every owned sink."""
        try:
            try:
                self.initialize()
            except BaseException as error:
                self.startup_error = error
                return
            finally:
                self.ready.set()
            while True:
                timeout = self.timers()
                try:
                    record = self.queue.get(timeout=timeout)
                except Empty:
                    continue
                if record is None:
                    break
                self.dispatch(record)
        finally:
            for sink in self.sinks:
                try:
                    sink.close()
                except Exception as error:
                    self.report(sink, error)

"""Measure queue admission, dispatch outcomes and drain independently of sink writes."""

import asyncio
import io
import threading
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

from lclang.logger import use_logger, use_logger_handler
from lclang.logger.console_sink import ConsoleSink


@pytest.mark.asyncio
async def test_peak_includes_dispatch_and_waiting_records() -> None:
    """Pausing the writer leaves an exact and stable count of outstanding work."""
    writing, resume = threading.Event(), threading.Event()

    class PausedConsole(io.StringIO):
        def write(self, text: str) -> int:
            writing.set()
            assert resume.wait(10)
            return super().write(text)

    console = PausedConsole()
    async with use_logger_handler({"console": {"stream": console}}) as runtime:
        logger = await use_logger()
        try:
            logger.info("writing")
            assert await asyncio.to_thread(writing.wait, 10)
            logger.info("waiting")
            logger.debug("filtered")
            pending = runtime.metrics
            assert pending.records_enqueued == pending.records_pending == pending.peak_pending == 3
            assert pending.records_dispatched == pending.records_written == 0
        finally:
            resume.set()
    drained = runtime.metrics
    assert drained.records_enqueued == drained.records_dispatched == drained.peak_pending == 3
    assert drained.records_pending == drained.records_failed == 0
    assert drained.records_written == drained.sinks["console"].records_written == 2
    assert drained.records_filtered == 1
    assert pending.records_pending == 3
    assert "waiting" in console.getvalue() and "filtered" not in console.getvalue()


@pytest.mark.asyncio
async def test_partial_success_and_complete_failure_have_distinct_outcomes() -> None:
    """A failed console and two successful files still complete just one record."""
    with (
        TemporaryDirectory() as directory,
        patch.object(ConsoleSink, "write", side_effect=OSError("console unavailable")),
        patch("sys.__stderr__", io.StringIO()),
    ):
        files = {
            "default": {"directory": directory, "level": "ERROR"},
            "first": {},
            "second": {},
        }
        async with use_logger_handler({"file": files}) as runtime:
            logger = await use_logger()
            logger.info("failed")
            logger.error("success")
        metrics = runtime.metrics
        assert metrics.records_enqueued == metrics.records_dispatched == 2
        assert metrics.records_failed == metrics.records_written == 1
        assert metrics.records_filtered == metrics.records_pending == 0
        assert metrics.writer_errors == metrics.sinks["console"].writer_errors == 2
        assert metrics.sinks["console"].records_written == 0
        for name in ("first", "second"):
            sink = metrics.sinks[f"file.{name}"]
            assert sink.records_written == 1 and sink.path is not None
            assert "success" in await asyncio.to_thread(sink.path.read_text, encoding="utf-8")

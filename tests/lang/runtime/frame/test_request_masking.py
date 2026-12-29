"""A child's mask protects its own observations of shared parent bindings."""

import asyncio

import pytest

from lclang.error import LclError
from lclang.lang import define_frame, define_module
from lclang.lang.engine.evaluator.display_capture import capture_runtime_display
from lclang.lang.engine.evaluator.lcl_function import LclFunctionValue
from lclang.logger import use_verbose
from tests.logger.verbose_support import capture_logger


@pytest.mark.asyncio
async def test_child_masks_host_values_new_evaluations_and_hits_before_repr() -> None:
    """The parent still owns the actual object and can display it independently."""
    calls = 0

    class Token:
        def __repr__(self) -> str:
            nonlocal calls
            calls += 1
            return "private-token"

    token = Token()
    logger, output = capture_logger()
    async with (
        define_frame(define_module("app", {"derived": "raw"}), preset={"raw": token}) as parent,
        parent.derive(define_module("child", {}), masked_names={"raw", "derived"}) as child,
    ):
        with use_verbose(logger), capture_runtime_display() as display:
            for name in ("raw", "derived", "derived"):
                assert await child.get(name) is token
                tree = "\n".join(display.to_lines())
                assert "*masked*" in tree and "private-token" not in tree
            assert await child.recalculate("derived") is token
        assert calls == 0
        text = output.getvalue()
        assert "private-token" not in text
        assert "Read raw from external input" in text and "Read derived from cache" in text
        with use_verbose(logger):
            assert await parent.get("derived") is token
        assert "private-token" in output.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("child_first", [False, True])
@pytest.mark.parametrize("fails", [False, True])
async def test_concurrent_readers_share_work_and_keep_separate_diagnostics(
    child_first: bool, fails: bool
) -> None:
    """Either reader may start the task or join it without changing the other's policy."""
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def read() -> str:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        if fails:
            raise ValueError("private-token")
        return "private-token"

    private_logger, private = capture_logger()
    public_logger, public = capture_logger()
    async with (
        define_frame(define_module("app", {"token": "read()"}), preset={"read": read}) as parent,
        parent.derive(define_module("child", {}), masked_names={"token"}) as child,
    ):
        with use_verbose(private_logger if child_first else public_logger):
            first = asyncio.create_task((child if child_first else parent).get("token"))
        await started.wait()
        with use_verbose(public_logger if child_first else private_logger):
            second = asyncio.create_task((parent if child_first else child).get("token"))
        await asyncio.sleep(0)
        release.set()
        results = await asyncio.gather(first, second, return_exceptions=True)
        protected, original = results if child_first else reversed(results)
        assert calls == 1
        assert "token" in private.getvalue() and "private-token" not in private.getvalue()
        if fails:
            assert isinstance(protected, LclError) and isinstance(original, LclError)
            assert "private-token" not in str(protected) and "*masked*" in str(protected)
            assert "private-token" in str(original)
            assert protected.code == original.code and protected.__cause__ is original.__cause__
            with pytest.raises(LclError) as cached:
                await parent.get("token")
            assert cached.value is original
        else:
            assert "*masked*" in private.getvalue() and "private-token" in public.getvalue()
            assert protected == original == "private-token"


@pytest.mark.asyncio
async def test_child_masks_cached_failures_and_refreshes_without_a_logger() -> None:
    """Mask the rendered error even if no verbose or display consumer is active."""
    async with (
        define_frame(define_module("app", {"token": '"private-token" / 0'})) as parent,
        parent.derive(define_module("child", {}), masked_names={"token"}) as child,
    ):
        with pytest.raises(LclError) as first:
            await parent.get("token")
        for read in (child.get, child.recalculate):
            with pytest.raises(LclError) as protected:
                await read("token")
            assert "*masked*" in str(protected.value)
            assert "private-token" not in str(protected.value)
            with pytest.raises(LclError) as original:
                await parent.get("token")
            assert "private-token" in str(original.value)
            assert (original.value is first.value) == (read == child.get)


@pytest.mark.asyncio
async def test_child_protects_inherited_function_calls_without_mutating_the_closure() -> None:
    """Calls through the child hide their arguments and body while the parent stays visible."""
    app = define_module("app", {"divide": "total -> total / 0"})
    async with (
        define_frame(app) as parent,
        parent.derive(define_module("child", {}), masked_names={"divide"}) as child,
    ):
        function = await child.get("divide")
        assert isinstance(function, LclFunctionValue) and await parent.get("divide") is function
        with pytest.raises(LclError) as hidden:
            await child.evaluate("divide(47)")
        call = hidden.value.evaluation_context[-1]
        assert call.kind == "function" and call.masked
        assert call.used_values[0].value == "*masked*"
        assert "total / 0" not in str(hidden.value)
        with pytest.raises(LclError) as visible:
            await function(47)
        assert "total / 0" in str(visible.value)
        assert visible.value.evaluation_context[-1].used_values[0].value == "47"


@pytest.mark.asyncio
async def test_parent_mask_and_external_failure_survive_child_reads() -> None:
    """Only callers with a stricter policy need a separate diagnostic."""
    future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    future.set_exception(ValueError("private-input"))
    async with (
        define_frame(
            define_module("app", {"hidden!": '"private-token" / 0'}), preset={"raw": future}
        ) as parent,
        parent.derive(define_module("child", {}), masked_names={"raw"}) as child,
    ):
        with pytest.raises(LclError) as first:
            await child.get("hidden")
        with pytest.raises(LclError) as cached:
            await parent.get("hidden")
        assert first.value is cached.value and first.value.masked
        assert "private-token" not in str(first.value)
        logger, output = capture_logger()
        with use_verbose(logger), pytest.raises(LclError) as protected:
            await child.get("raw")
        assert "private-input" not in output.getvalue() + str(protected.value)
        assert "*masked*" in output.getvalue() and protected.value.masked
        with pytest.raises(LclError) as original:
            await parent.get("raw")
        assert "private-input" in str(original.value)

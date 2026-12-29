"""The one-shot configuration API owns its Frame through evaluation and cleanup."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from lclang.config import evaluate_config, load_config
from lclang.error import LanguageErrorCode, LclError, LclErrorGroup, RuntimeErrorCode
from lclang.lang import Frame
from tests.lang.runtime.frame.lifecycle_support import SyncResource


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "fail_close"),
    [("success", False), ("error", False), ("success", True), ("error", True), ("cancel", True)],
)
async def test_evaluation_and_cleanup_outcomes(
    outcome: str, fail_close: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the temporary Frame ID, original causes, failure order and cancellation."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "lifecycle.lclcfg"
        path.write_text("resource: acquire()\nresult: process(resource)\n", encoding="utf-8")
        config = await load_config(path)

    evaluation = ValueError("evaluation")
    cleanup = OSError("cleanup")
    resource = SyncResource("owned", [], cleanup if fail_close else None)
    closed: list[Frame] = []
    close = Frame.close

    async def observe_close(frame: Frame) -> None:
        closed.append(frame)
        await close(frame)

    def process(value: object) -> str:
        assert value is resource and resource.calls == 0
        if outcome == "error":
            raise evaluation
        if outcome == "cancel":
            raise asyncio.CancelledError
        return "done"

    monkeypatch.setattr(Frame, "close", observe_close)
    run = evaluate_config(
        config, "result", values={"acquire": lambda: resource, "process": process}
    )
    if outcome == "cancel":
        with pytest.raises(asyncio.CancelledError) as cancelled:
            await run
        cause = cancelled.value.__cause__
        assert isinstance(cause, LclError)
        assert cause.code == RuntimeErrorCode.E36_RESOURCE_CLEANUP_FAILURE
        assert cause.__cause__ is cleanup
    elif outcome == "error" and fail_close:
        with pytest.raises(LclErrorGroup) as combined:
            await run
        assert combined.value.code == RuntimeErrorCode.E36_SCOPE_CLEANUP_FAILURE
        first, second = combined.value.exceptions
        assert isinstance(first, LclError)
        assert first.code == LanguageErrorCode.E32_HOST_CALL_FAILURE
        assert first.__cause__ is evaluation
        assert isinstance(second, LclError)
        assert second.code == RuntimeErrorCode.E36_RESOURCE_CLEANUP_FAILURE
        assert second.__cause__ is cleanup
    elif outcome == "error" or fail_close:
        with pytest.raises(LclError) as single:
            await run
        if fail_close:
            assert single.value.code == RuntimeErrorCode.E36_RESOURCE_CLEANUP_FAILURE
            assert single.value.__cause__ is cleanup
        else:
            assert single.value.code == LanguageErrorCode.E32_HOST_CALL_FAILURE
            assert single.value.__cause__ is evaluation
    else:
        assert await run == "done"
    assert resource.calls == 1
    (temporary,) = closed
    assert temporary.frame_id == f"config:{config.root_origin.name}"
    assert temporary.closed

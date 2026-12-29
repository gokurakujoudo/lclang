"""Observe live task nodes when cancellation prevents returning a result tree."""

import pytest

import lclang.workflow as wf


def record_sub_tasks(monkeypatch: pytest.MonkeyPatch) -> list[wf.ExecutionStatusTree]:
    """Keep the actual task nodes in creation order, including repeated names."""
    nodes: list[wf.ExecutionStatusTree] = []
    add_sub_task = wf.ExecutionStatusManager.add_sub_task

    def record(
        manager: wf.ExecutionStatusManager,
        name: str,
        description: str,
        status: wf.ExecutionStatus = wf.ExecutionStatus.PENDING,
    ) -> wf.ExecutionStatusManager:
        child = add_sub_task(manager, name, description, status)
        nodes.append(child.current)
        return child

    monkeypatch.setattr(wf.ExecutionStatusManager, "add_sub_task", record)
    return nodes

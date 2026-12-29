"""Workflow definition and static rendering contracts."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import pytest

import lclang.workflow as wf
from lclang.error import LclValidationError, LclWorkflowError, WorkflowErrorCode
from lclang.utils.text_tree import render_text_tree
from lclang.workflow.definition_rendering import build_context_display


@dataclass
class ContextArgs:
    """Arguments used by the rendering context."""

    seed: int


@dataclass
class ContextOutputs:
    """Outputs used by the rendering context."""

    resource: int


@dataclass
class RootArgs:
    """Arguments used by the rendering task."""

    source: int
    literal: int = 100


@dataclass
class RootOutputs:
    """Outputs used by the rendering task."""

    result: int
    ignored: int = 0


async def root_action(
    context: wf.TaskContext,
    args: RootArgs,
    status_mgr: wf.ExecutionStatusManager,
) -> RootOutputs:
    """Return one rendered output.

    :param context: Current task execution context.
    :param args: Materialized task arguments.
    :param status_mgr: Current task status manager.
    :returns: Rendered output value.
    """
    del context, status_mgr
    return RootOutputs(args.source + args.literal)


@asynccontextmanager
async def resource_context(
    context: wf.TaskContext,
    args: ContextArgs,
    status_mgr: wf.ExecutionStatusManager,
) -> AsyncGenerator[ContextOutputs]:
    """Yield one unused rendering resource.

    :param context: Current task context.
    :param args: Materialized context arguments.
    :param status_mgr: Context-task status manager.
    :returns: Async iterator yielding one resource.
    """
    del context, status_mgr
    yield ContextOutputs(args.seed)


def test_workflow_to_lines_renders_context_scope_and_field_flows() -> None:
    """Contexts wrap child tasks and mappings use stable field-flow notation."""
    source = wf.define_variable[int]("source", "Source value", is_masked=True)
    resource = wf.define_variable[int]("resource")
    result = wf.define_variable[int]("result")

    context_task = wf.define_context_task(
        "resource_context",
        "Provide resource",
        resource_context,
        ContextArgs(seed=source.quote),
        ContextOutputs(resource=resource.quote),
    )
    child = wf.define_task("child", "Child task")
    root = wf.define_task(
        "root",
        "Root task",
        task_action=root_action,
        args_mapping=RootArgs(source=source.quote),
        outputs_mapping=RootOutputs(result=result.quote),
        context_tasks=[context_task],
        children=[child],
    )
    workflow = wf.define_workflow("Example workflow", root_task=root)
    context_lines = render_text_tree(build_context_display(root, 0), prefix="  ", connector="└─ ")
    assert context_lines[0].startswith("  └─ enter context resource_context")
    assert context_lines[-1].startswith("     └─ exit context resource_context")

    assert workflow.to_lines() == [
        'Workflow "WORKFLOW: Example workflow"',
        '└─ task root "Root task" args=RootArgs{source <- $source!, literal <- 100} '
        "outputs=RootOutputs{result -> $result, ignored -> <unmapped>}",
        '   └─ enter context resource_context "Provide resource" '
        "args=ContextArgs{seed <- $source!} "
        "outputs=ContextOutputs{resource -> $resource}",
        '      ├─ task child "Child task" args=<none> outputs=<none>',
        '      └─ exit context resource_context "Provide resource" '
        "args=ContextArgs{seed <- $source!} "
        "outputs=ContextOutputs{resource -> $resource}",
    ]


@pytest.mark.parametrize("title", [" Daily\n settlement ", "  WORKFLOW:\tDaily  settlement "])
def test_workflow_title_has_one_prefix_after_normalization(title: str) -> None:
    """Reusing a workflow title preserves its marker and the task's own title."""
    task = wf.define_task("run", "Daily settlement")
    workflow = wf.define_workflow(title, task)
    assert workflow.title == "WORKFLOW: Daily settlement"
    assert wf.define_workflow(workflow.title, task).title == workflow.title
    assert task.title == "Daily settlement"


def test_static_rendering_keeps_nested_contexts_and_reverse_exits() -> None:
    """Show both sibling branches inside the innermost context without invoking callbacks."""
    contexts = [
        wf.define_context_task(name, name.title(), resource_context, ContextArgs(1))
        for name in ("outer", "inner")
    ]
    root = wf.define_task(
        "root",
        "Root",
        context_tasks=contexts,
        children=[wf.define_task("one", "One"), wf.define_task("two", "Two")],
    )
    assert wf.define_workflow("Nested", root).to_lines() == [
        'Workflow "WORKFLOW: Nested"',
        '└─ task root "Root" args=<none> outputs=<none>',
        '   └─ enter context outer "Outer" args=ContextArgs{seed <- 1} outputs=<none>',
        '      ├─ enter context inner "Inner" args=ContextArgs{seed <- 1} outputs=<none>',
        '      │  ├─ task one "One" args=<none> outputs=<none>',
        '      │  ├─ task two "Two" args=<none> outputs=<none>',
        '      │  └─ exit context inner "Inner" args=ContextArgs{seed <- 1} outputs=<none>',
        '      └─ exit context outer "Outer" args=ContextArgs{seed <- 1} outputs=<none>',
    ]


def test_tree_render_failure_keeps_the_workflow_code_and_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The workflow boundary classifies native failures in the shared renderer."""
    original = OSError("render")

    def fail(*args: object, **kwargs: object) -> None:
        raise original

    workflow = wf.define_workflow("Example", wf.define_task("root", "Root"))
    monkeypatch.setattr("lclang.workflow.definition_rendering.render_text_tree", fail)
    with pytest.raises(LclWorkflowError) as caught:
        workflow.to_lines()
    assert caught.value.code == WorkflowErrorCode.E31_TASK_EXECUTION_NATIVE_FAILURE
    assert caught.value.__cause__ is original


def test_workflow_definition_rejects_duplicate_ids_and_cycles() -> None:
    """The reusable tree has globally unique IDs and cannot contain a cycle."""
    duplicate = wf.define_task("same", "Duplicate")
    root = wf.define_task("same", "Root", children=[duplicate])
    with pytest.raises(LclValidationError, match="duplicate workflow task ID"):
        wf.define_workflow("Invalid", root)

    children: list[wf.TaskNode] = []
    cyclic = wf.define_task("cyclic", "Cyclic", children=children)
    children.append(cyclic)
    assert cyclic.children == ()

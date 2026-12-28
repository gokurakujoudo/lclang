"""Keep diagnostics bounded and snapshot identity stable for host source names."""

from enum import StrEnum

import pytest

from lclang.config import ConfigSchema, analyze_config, parse_config_tolerant


@pytest.mark.parametrize(("count", "template"), [(600, "[a{j}]"), (14, "(a{j}, a{j})")])
def test_shared_and_deep_types_have_bounded_diagnostics(count: int, template: str) -> None:
    """Type descriptions must fit even when a short input describes a large graph."""
    schema = ConfigSchema()
    schema.define_field("x", int)
    fields = [f"a{i}: " + template.format(j=i - 1) for i in range(1, count + 1)]
    source = "\n".join(["a0: 1", *fields, f"x: a{count}"])
    result = analyze_config(source, schema=schema)
    (problem,) = result.diagnostics
    assert problem.code == "LCL341191"
    assert problem.actual_type and len(problem.actual_type) <= 512
    assert "…" in problem.actual_type and len(problem.message) < 1024
    assert problem.span and problem.span.start.line == count + 2


def test_str_enum_source_name_round_trips() -> None:
    """A string enum accepted during parsing also matches the saved source identity."""

    class Document(StrEnum):
        TASKS = "tasks"

    draft = parse_config_tolerant("x: 1", source_name=Document.TASKS)
    result = analyze_config(draft, source_name=Document.TASKS)
    assert result.documents[0].syntax is draft
    assert not result.diagnostics


def test_enum_namespace_is_not_a_member() -> None:
    """A reference to the enum class cannot supply one of its instances."""
    from lclang.lang.types import TypeEnvironment

    class Status(StrEnum):
        READY = "ready"

    host = TypeEnvironment()
    host.define_enum("Status", Status)
    host.define_variable("status", Status)
    schema = ConfigSchema()
    schema.define_field("entries.*", Status)
    draft = "entries.a: Status\nentries.b: Status.READY\nentries.c: status"
    result = analyze_config(draft, environment=host.freeze(), schema=schema)
    (issue,) = result.diagnostics
    assert issue.code == "LCL341191" and issue.span and issue.span.start.line == 1
    assert issue.expected_type == "Status" and issue.actual_type == "type[Status]"

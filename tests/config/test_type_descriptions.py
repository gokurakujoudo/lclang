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


class State(StrEnum):
    """A host enum with a distinct class object and instance values."""

    DONE = "done"


def takes_type(enum_type: type[State]) -> bool:
    """Require the enum class itself as the argument."""
    raise AssertionError


def test_enum_annotation_and_runtime_fallback_distinguish_class_objects() -> None:
    """Keep catalog metadata stable while binding enum namespaces as class objects."""
    from lclang.lang.types import TypeEnvironment

    host = TypeEnvironment()
    host.define_enum("Status", State)
    host.define_function("takes_type", takes_type)
    snapshot = host.freeze()
    assert snapshot.bindings["Status"].type.kind == "enum"
    assert snapshot.bindings["takes_type"].type.signatures[0].parameters[0].type.kind == "class"
    schema = ConfigSchema()
    schema.define_field("classes.*", type[State])
    schema.define_field("Status", type[State])
    draft = (
        "Status: RUNTIME_OVERRIDE\nclasses.a: Status\nclasses.b: Status.DONE\n"
        "valid: takes_type(Status)\ninvalid: takes_type(Status.DONE)"
    )
    result = analyze_config(draft, environment=snapshot, schema=schema)
    assert [(d.code, d.span.start.line) for d in result.diagnostics if d.span] == [
        ("LCL341191", 3),
        ("LCL152191", 5),
    ]
    assert result.diagnostics[0].actual_type == "State"
    assert result.diagnostics[0].expected_type == "type[State]"


def test_calendar_fields_distinguish_the_enum_class_and_members() -> None:
    """Match calendar results to the same Python enum as a direct member reference."""
    from datetime import date
    from typing import cast

    from lclang.lang.types import TypeEnvironment
    from lclang.utils.calendar import DayType

    host = TypeEnvironment()
    host.define_variable("day", date)
    schema = ConfigSchema()
    schema.define_field("values.*", DayType)
    schema.define_field("classes.*", type[DayType])
    draft = (
        "values.a: calendars.DayType.BusinessDay\n"
        "values.b: calendars.ALL_WEEKDAYS.get_day_type(day)\n"
        "values.c: calendars.DayType\n"
        "classes.a: calendars.DayType\n"
        "classes.b: calendars.DayType.BusinessDay\n"
        "classes.c: calendars.ALL_WEEKDAYS.get_day_type(day)"
    )
    result = analyze_config(draft, schema=schema, environment=host.freeze())
    member = "calendars.DayType"
    owner = "type[calendars.DayType]"
    assert [
        (d.code, d.span.start.line, d.expected_type, d.actual_type)
        for d in result.diagnostics
        if d.span
    ] == [
        ("LCL341191", 3, member, owner),
        ("LCL341191", 5, owner, member),
        ("LCL341191", 6, owner, member),
    ]
    fields = cast(dict[str, dict[str, object]], schema.export_metadata()["fields"])
    assert fields["values.*"]["type"] == {"kind": "enum", "name": member}
    assert fields["classes.*"]["type"] == {"kind": "class", "name": member}


@pytest.mark.parametrize("strict", [False, True])
def test_calendar_field_compatibility_only_relaxes_published_member_values(strict: bool) -> None:
    """Matching strings still cannot supply a class object, even in compatibility mode."""
    from lclang.lang.analysis import AnalysisOptions
    from lclang.utils.calendar import DayType

    schema = ConfigSchema()
    schema.define_field("day", DayType)
    schema.define_field("owner", type[DayType])
    schema.define_field("other", DayType)
    result = analyze_config(
        'day: "Holiday"\nowner: "Holiday"\nother: "Workday"',
        schema=schema,
        options=AnalysisOptions(strict_enums=strict),
    )
    assert [(d.code, d.severity) for d in result.diagnostics] == [
        ("LCL341191", "error" if strict else "warning"),
        ("LCL341191", "error"),
        ("LCL341191", "error"),
    ]

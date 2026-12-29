"""Check static configuration diagnostics, selected names and snapshot reuse."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import cast

import pytest

from lclang.config import (
    ConfigAnalysisResult,
    ConfigLoadLimits,
    ConfigSchema,
    analyze_config,
    parse_config_tolerant,
)
from lclang.error import ConfigurationErrorCode, LanguageErrorCode, LclValidationError
from lclang.lang import parse_expression_tolerant
from lclang.lang.analysis import AnalysisOptions
from lclang.lang.types import TypeDescriptor, TypeEnvironment
from lclang.utils.calendar import BDCalendar


def get_type(result: ConfigAnalysisResult, path: str) -> TypeDescriptor:
    """Read the last local declaration's own inferred type."""
    return next(
        symbol.type
        for symbol in reversed(result.symbols)
        if symbol.document_id == 0 and symbol.qualified_name == path
    )


def test_calendar_result_annotation_keeps_builtin_methods_and_checks() -> None:
    """Use the standard interface through a host function and the calendar namespace."""

    def calendar() -> BDCalendar:
        raise AssertionError("Static analysis must never call the provider.")

    host = TypeEnvironment()
    host.define_function("get_calendar", calendar)
    host.define_variable("day", date)
    source = (
        "start: get_calendar().shift_bd(day, -1)\n"
        'end: calendars.ALL_WEEKDAYS.shift_bd(day, "bad")'
    )
    result = analyze_config(source, environment=host.freeze())
    assert get_type(result, "start") == TypeDescriptor("named", name="date")
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191" and issue.span and issue.span.start.line == 2
    assert source[issue.span.start.offset : issue.span.end.offset] == '"bad"'


def test_check_effective_types_and_highlight_an_offending_list_element() -> None:
    """Check the final task fields and retain the exact offending physical range."""

    class TaskDependency:
        pass

    schema = ConfigSchema()
    schema.define_field("tasks.*.argv", list[str])
    schema.define_field("tasks.*.priority", int)
    schema.define_field("tasks.*.not_before", datetime | None)
    schema.define_field("tasks.*.skip_when", bool)
    schema.define_field("tasks.*.timeout", timedelta | None)
    schema.define_field("tasks.*.expected_exit_codes", list[int] | None)
    schema.define_field("tasks.*.depends", TaskDependency | None)
    env = TypeEnvironment()
    env.define_variable("as_of_date", date)
    env.define_variable("required", TaskDependency)
    text = (
        'tasks.old.priority: "superseded"\r\n'
        "tasks.old.priority: 1\r\n"
        'tasks.nav.argv: [\r\n    "python🚉",\r\n    123,\r\n]\r\n'
        'tasks.nav.priority: "3000"\r\n'
        "tasks.nav.not_before: as_of_date\r\n"
        "tasks.nav.skip_when: 1\r\n"
        "tasks.nav.timeout: None\r\n"
        "tasks.nav.expected_exit_codes: statuses\r\n"
        "tasks.nav.depends: required\r\n"
        "statuses: [0,1,2]\r\n"
    )
    result = analyze_config(text, schema=schema, environment=env.freeze())
    assert len(result.diagnostics) == 4
    assert all(
        issue.code == ConfigurationErrorCode.E41_FIELD_TYPE_MISMATCH for issue in result.diagnostics
    )
    assert [(issue.expected_type, issue.actual_type) for issue in result.diagnostics] == [
        ("str", "int"),
        ("int", "str"),
        ("datetime | None", "date"),
        ("bool", "int"),
    ]
    first = result.diagnostics[0]
    assert first.span is not None and first.span.snapshot is None and first.document_id == 0
    assert (first.span.start.line, first.span.start.column) == (5, 5)
    assert text[first.span.start.offset : first.span.end.offset] == "123"
    assert "tasks.nav.argv" in first.message and "list[str]" in first.message
    assert get_type(result, "tasks.nav.depends").name == "TaskDependency"
    assert result.get_type_at(first.span.start) == TypeDescriptor("named", name="int")


def test_dependency_methods_and_enum_fields_are_checked_without_host_calls() -> None:
    """Keep a task state's identity through a method call and a forward reference."""

    class TaskState(StrEnum):
        SUCCESS = "Success"

    class StateGroup(StrEnum):
        SUCCESS = "SuccessGroup"

    class TaskDependency:
        pass

    class TaskReference:
        def require(self, required: TaskState | StateGroup | list[TaskState]) -> TaskDependency:
            raise AssertionError("No dependency may be created.")

    class Dependencies:
        def task(self, name: str) -> TaskReference:
            raise AssertionError("No task may be looked up.")

    env = TypeEnvironment()
    env.define_enum("TaskState", TaskState)
    env.define_enum("StateGroup", StateGroup)
    env.define_class(TaskReference)
    env.define_class(TaskDependency)
    env.define_namespace("dep", Dependencies)
    schema = ConfigSchema()
    schema.define_field("tasks.*.depends", TaskDependency | None)
    schema.define_field("tasks.*.state", TaskState)
    text = (
        'tasks.nav.depends: dep.task("prices").require(group)\n'
        'tasks.fx.depends: dep.task("prices").require("Success")\n'
        "tasks.nav.state: TaskState.SUCCESS\n"
        "tasks.fx.state: group\n"
        "group: StateGroup.SUCCESS\n"
    )
    result = analyze_config(text, environment=env.freeze(), schema=schema)
    assert get_type(result, "tasks.nav.depends").name == "TaskDependency"
    call, field = result.diagnostics
    assert call.code == LanguageErrorCode.E52_ARGUMENT_TYPE_MISMATCH
    assert call.span and text[call.span.start.offset : call.span.end.offset] == '"Success"'
    assert field.code == ConfigurationErrorCode.E41_FIELD_TYPE_MISMATCH
    assert (field.expected_type, field.actual_type) == ("TaskState", "StateGroup")


def test_forward_dotted_paths_cycles_and_overrides_share_one_scope() -> None:
    """Resolve long chains and unrelated declarations even in the presence of a cycle."""
    text = (
        "first: tasks.nav.codes[0]\n"
        'tasks.nav.codes: ["earlier"]\n'
        "tasks.nav.codes: codes\n"
        "codes: [step0]\n"
        "loop: other\nother: loop\n"
        + "".join(f"step{i}: step{i+1}\n" for i in range(1050))
        + "step1050: 7\n"
    )
    result = analyze_config(text, options=AnalysisOptions(include_standard_types=False))
    assert not result.diagnostics
    assert get_type(result, "first").name == "int"
    assert get_type(result, "loop").kind == "unknown"
    assert get_type(result, "other").kind == "unknown"
    leaves = [symbol for symbol in result.symbols if symbol.qualified_name == "tasks.nav.codes"]
    assert [leaf.type.args[0].name for leaf in leaves] == ["str", "int"]
    assert result.references[2].symbol_id == leaves[1].symbol_id


def test_markers_and_masked_overrides_never_expose_the_original_value() -> None:
    """Keep runtime fallback types and avoid rendering masked details."""
    env = TypeEnvironment()
    env.define_variable("host", int)
    env.define_variable("must_replace", str)
    schema = ConfigSchema()
    schema.define_field("secret", int)
    schema.define_field("host", str)
    result = analyze_config(
        'secret!: 1\nsecret: "sensitive"\nhost: RUNTIME_OVERRIDE\n'
        "must_replace: NEED_OVERRIDE\npaths: FRAME_PROXY\npaths.item: host\n",
        environment=env.freeze(),
        schema=schema,
    )
    masked, unmasked = result.diagnostics
    assert "sensitive" not in repr(result.diagnostics) and "masked" in masked.message
    assert masked.expected_type is None and masked.actual_type is None
    assert unmasked.expected_type == "str" and unmasked.actual_type == "int"
    assert get_type(result, "must_replace").kind == "unknown"
    assert get_type(result, "paths").kind == "unknown"
    assert get_type(result, "paths.item").name == "int"


def test_missing_names_and_unresolved_imports_have_distinct_diagnostics() -> None:
    """An unresolved namespace must not hide errors outside its path."""
    text = (
        'import? "missing.lclcfg" as rates.market\n'
        "a: rates.market?.quote\n"
        "b: rates.spelling\n"
        "c: unknown\n"
    )
    result = analyze_config(text, source_path="root.lclcfg")
    assert [issue.code for issue in result.diagnostics] == [
        ConfigurationErrorCode.E42_UNRESOLVED_TARGET,
        LanguageErrorCode.E51_UNKNOWN_SYMBOL,
        LanguageErrorCode.E51_UNKNOWN_SYMBOL,
    ]
    (introduction,) = result.imports
    assert introduction.alias == "rates.market" and introduction.optional
    assert get_type(result, "a").kind == "unknown"
    assert [issue.span.start.line for issue in result.diagnostics if issue.span] == [1, 3, 4]


def test_using_may_supply_unresolved_names_but_known_fields_are_still_checked() -> None:
    """Keep unknown input open and preserve definite errors in local declarations."""
    schema = ConfigSchema()
    schema.define_field("count", int)
    result = analyze_config(
        'using? f"{profile}.lclcfg"\npaths.value: 1\n'
        'x: missing\ny: paths?.other\ncount: "bad"\n',
        schema=schema,
    )
    assert [issue.code for issue in result.diagnostics] == [
        ConfigurationErrorCode.E42_UNRESOLVED_TARGET,
        ConfigurationErrorCode.E41_FIELD_TYPE_MISMATCH,
    ]
    assert get_type(result, "x").kind == "unknown" and get_type(result, "y").kind == "unknown"


def test_recovered_fragments_retain_their_receiver_and_following_declarations() -> None:
    """Reuse the editor snapshot and recover later names after interrupted member access."""
    env = TypeEnvironment()
    env.define_variable("prices", date)
    text = "first: prices.\nsecond: external\nthird: 3"
    syntax = parse_config_tolerant(text, source_name="draft", revision="r2")
    result = analyze_config(syntax, environment=env.freeze())
    assert result.documents[0].syntax is syntax
    assert get_type(result, "third").name == "int"
    assert (
        len(result.diagnostics) >= 2
        and result.diagnostics[-1].code == LanguageErrorCode.E51_UNKNOWN_SYMBOL
    )
    assert result.get_type_at(
        syntax.source.get_position_at(text.index("prices"))
    ) == TypeDescriptor("named", name="date")


def test_existing_snapshot_requires_consistent_identity_and_configuration_kind() -> None:
    """Reject an unrelated editor revision or expression in a configuration request."""
    path = Path("example.lclcfg").absolute()
    syntax = parse_config_tolerant("x: 2", source_name="local", source_path=path, revision="r1")
    assert (
        analyze_config(syntax, source_name="local", source_path=path, revision="r1")
        .documents[0]
        .syntax
        is syntax
    )
    incompatible: tuple[Callable[[], ConfigAnalysisResult], ...] = (
        lambda: analyze_config(syntax, revision="r2"),
        lambda: analyze_config(syntax, source_name="other"),
        lambda: analyze_config(syntax, source_path="other.lclcfg"),
    )
    for invalid in incompatible:
        with pytest.raises(LclValidationError) as mismatch:
            invalid()
        assert mismatch.value.code == LanguageErrorCode.E56_CONFLICTING_DOCUMENT_METADATA
    with pytest.raises(LclValidationError) as kind:
        analyze_config(parse_expression_tolerant("x"))
    assert kind.value.code == LanguageErrorCode.E56_WRONG_DOCUMENT_KIND
    with pytest.raises(LclValidationError) as detached:
        analyze_config(replace(syntax))
    assert detached.value.code == LanguageErrorCode.E56_INVALID_ANALYSIS_ARGUMENT
    with pytest.raises(LclValidationError) as schema:
        analyze_config(syntax, schema=cast(ConfigSchema, object()))
    assert schema.value.code == LanguageErrorCode.E56_INVALID_ANALYSIS_ARGUMENT


def test_scoped_environment_forward_lookups_follow_the_definition_order() -> None:
    """Honor attribute and get overrides even when the concrete value is declared later."""
    result = analyze_config(
        'left: env.get("PORT")\nright: env.get(default=0,name="PORT")\n'
        'port: env.PORT\nother: env.get("UNDECLARED")\n'
        'dynamic: env.get(label)\nlabel: "PORT"\nenv.PORT: 80\n'
        "fields: env.field_names()\n"
    )
    assert not result.diagnostics
    assert all(get_type(result, key).name == "int" for key in ("left", "right", "port"))
    assert get_type(result, "other").kind == "union"
    assert get_type(result, "dynamic").kind == "unknown"
    assert get_type(result, "fields").name == "list"


def test_environment_calls_still_require_a_name_with_a_scoped_override() -> None:
    """Do not treat the supplied default as the name of a later override."""
    result = analyze_config('port: env.get(default="PORT")\nenv.PORT: 80')
    (issue,) = result.diagnostics
    assert issue.code == LanguageErrorCode.E52_NO_MATCHING_OVERLOAD
    assert get_type(result, "port").kind == "unknown"


def test_incomplete_replacement_keeps_its_mask_and_shadows_an_earlier_rule() -> None:
    """Never check a stale winner or leak a partial masked expression into a message."""
    schema = ConfigSchema()
    schema.define_field("key", int)
    result = analyze_config(
        'key: "earlier"\nkey!: forbidden.\ncopy: key\n',
        schema=schema,
    )
    assert result.diagnostics
    assert all(
        issue.code != ConfigurationErrorCode.E41_FIELD_TYPE_MISMATCH for issue in result.diagnostics
    )
    assert "forbidden" not in repr(result.diagnostics)
    assert get_type(result, "copy").kind == "unknown"


def test_analysis_limits_include_the_root_document() -> None:
    """Stop before binding when the source or declaration count exceeds its ceiling."""
    text = "a: 1\nb: 2"
    for limits, code in (
        (
            ConfigLoadLimits(max_characters=len(text) - 1),
            ConfigurationErrorCode.E23_CONFIG_CHARACTER_LIMIT_EXCEEDED,
        ),
        (
            ConfigLoadLimits(max_declarations=1),
            ConfigurationErrorCode.E23_CONFIG_DECLARATION_LIMIT_EXCEEDED,
        ),
    ):
        result = analyze_config(text, limits=limits)
        (issue,) = result.diagnostics
        assert issue.code == code and not result.symbols and not result.expression_types
    assert not analyze_config(
        text, limits=ConfigLoadLimits(max_characters=len(text), max_declarations=2)
    ).diagnostics


def test_a_later_complete_assignment_replaces_a_partial_value() -> None:
    """Retain partial names for navigation and use the final completed declaration."""
    result = analyze_config(
        "item!: private_item.\nitem: 12\ncopy: item\nother: interrupted.\nunknown: other"
    )
    assert result.diagnostics
    assert get_type(result, "copy").name == "int"
    assert get_type(result, "unknown").kind == "unknown"
    assert "private_item" not in repr(result.diagnostics)

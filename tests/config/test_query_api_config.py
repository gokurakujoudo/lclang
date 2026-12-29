"""Exercise per-document completions through the public configuration API."""

from enum import StrEnum
from pathlib import Path

import pytest

from lclang.config import (
    ConfigLoadLimits,
    ConfigSchema,
    ConfigSources,
    analyze_config,
    parse_config_tolerant,
)
from lclang.error import LclValidationError
from lclang.lang import SourcePosition
from lclang.lang.types import (
    CallableSignature,
    ParameterSpec,
    TypeBinding,
    TypeDescriptor,
    TypeEnvironment,
)


@pytest.mark.parametrize(
    ("source", "name"),
    [("copy: password\nx: cop¦", "copy"), ("x: [c¦ for c in [password]]", "c")],
)
def test_masked_values_do_not_flow_into_aliases_or_iteration_targets(
    source: str, name: str
) -> None:
    """A derived name remains visible without private literal values or help text."""
    private = TypeDescriptor("literal", literals=("private-key",))
    env = TypeEnvironment()
    env.define_binding(TypeBinding("password", private, masked=True, description="private-text"))
    result = analyze_config(source.replace("¦", ""), environment=env.freeze())
    cursor = result.documents[0].syntax.source.get_position_at(source.index("¦"))
    context = result.get_context_at(cursor)
    assert context
    alias = next(symbol for symbol in context.visible_symbols if symbol.name == name)
    assert alias.type.kind == "unknown" and not alias.description
    item = next(item for item in result.get_completions_at(cursor) if item.label == name)
    assert item.type == alias.type and not item.description
    host = next(symbol for symbol in result.symbols if symbol.name == "password")
    assert host.type.kind == "unknown" and not host.description


def test_masked_function_alias_has_no_signature_or_keyword_suggestions() -> None:
    """An alias must not disclose the signature of a masked host function."""
    env = TypeEnvironment()
    private = TypeDescriptor("literal", literals=("private-key",))
    signature = CallableSignature((ParameterSpec("private_arg", private),), private)
    function = TypeDescriptor("callable", signatures=(signature,))
    env.define_binding(TypeBinding("token", function, kind="function", masked=True))
    result = analyze_config("copy: token\nx: copy(", environment=env.freeze())
    cursor = result.documents[0].syntax.document.span.end
    assert result.get_signature_at(cursor) is None
    assert not any(item.kind == "keyword" for item in result.get_completions_at(cursor))


def test_recovered_enum_argument_keeps_the_next_field_diagnostic() -> None:
    """Use frozen declarations and a schema while one call is unfinished."""

    class TaskState(StrEnum):
        SUCCESS = "ok"
        ERROR = "failed"

    class Prices:
        def require(self, required: TaskState) -> bool:
            raise AssertionError("Business methods must never run.")

    env = TypeEnvironment()
    env.define_class(Prices)
    env.define_variable("prices", Prices)
    env.define_enum("TaskState", TaskState)
    schema = ConfigSchema()
    schema.define_field("tasks.*.priority", int)
    text = 'tasks.nav.depends: prices.require(TaskState.\ntasks.nav.priority: "3000"'
    parsed = parse_config_tolerant(text, revision="draft")
    result = analyze_config(parsed, environment=env.freeze(), schema=schema)
    cursor = parsed.source.get_position_at(text.index("\n"))
    context = result.get_context_at(cursor)
    assert context and context.receiver_type and context.receiver_type.kind == "class"
    assert context.expected_type and context.expected_type.kind == "enum"
    assert [item.label for item in result.get_completions_at(cursor)] == ["SUCCESS", "ERROR"]
    signature = result.get_signature_at(cursor)
    assert signature and signature.argument_index == 0
    assert any(
        issue.code == "LCL341191" and issue.span and issue.span.start.line == 2
        for issue in result.diagnostics
    )


def test_import_occurrences_use_distinct_fields_with_frozen_hints() -> None:
    """The same imported revision can have two independent schema prefixes."""
    sources = ConfigSources()
    sources.define_source("part.lclcfg", "tasks.nav.")
    schema = ConfigSchema()
    schema.define_field("one.tasks.nav.argv", list[str])
    schema.define_field("two.tasks.nav.priority", int)
    root = 'import f"{__dir__}/part.lclcfg" as one\nimport f"{__dir__}/part.lclcfg" as two'
    result = analyze_config(root, source_path=Path("main.lclcfg"), sources=sources, schema=schema)
    schema.define_field("one.tasks.nav.later", bool)
    assert len(result.documents) == 3
    for number, expected in ((1, "argv"), (2, "priority")):
        position = result.documents[number].syntax.document.span.end
        (item,) = result.get_completions_at(position, document_id=number)
        assert item.label == expected


def test_scope_recovery_does_not_leak_later_globals() -> None:
    """A parameter shadows an outer name only in the incomplete arrow."""
    result = analyze_config("name: 5\nx: (name)->name.\ny: name")
    (parameter,) = [s for s in result.symbols if s.kind == "parameter"]
    (global_name,) = [s for s in result.symbols if s.kind == "definition" and s.name == "name"]
    assert [r.symbol_id for r in result.references] == [parameter.symbol_id, global_name.symbol_id]
    for source in ("x: (name)->name.", "x: [v for v in [1, 2]\ny: x"):
        draft = analyze_config(source)
        assert not any(issue.code == "LCL151311" for issue in draft.diagnostics)


def test_configuration_over_the_work_limit_has_no_cursor_evidence() -> None:
    """A rejected document still checks input coordinates."""
    result = analyze_config("x: 1", limits=ConfigLoadLimits(max_characters=1))
    cursor = result.documents[0].syntax.document.span.end
    assert result.get_context_at(cursor) is None
    assert result.get_signature_at(cursor) is None
    assert result.get_completions_at(cursor) == ()
    with pytest.raises(LclValidationError):
        result.get_completions_at(SourcePosition(1, 1, 3))

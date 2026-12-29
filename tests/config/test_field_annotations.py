"""Check field registration when a type name has no Python namespace."""

from annotationlib import ForwardRef
from types import GenericAlias
from typing import Any, Literal

import pytest

from lclang.config import ConfigSchema, analyze_config
from lclang.error import LclValidationError
from lclang.lang.types import TypeDescriptor


@pytest.mark.parametrize("primitive", [int, str, bytes, float, bool])
def test_field_names_match_resolved_types(primitive: type) -> None:
    """Expose the same metadata for the two spellings, including nested references."""
    by_name, by_type = ConfigSchema(), ConfigSchema()
    by_name.define_field("value", primitive.__name__)
    by_name.define_field("items", GenericAlias(list, ForwardRef(primitive.__name__)))
    by_type.define_field("value", primitive)
    by_type.define_field("items", GenericAlias(list, primitive))
    assert by_name.export_metadata() == by_type.export_metadata()


def test_text_rule_checks_only_the_effective_value() -> None:
    """Point to the bad value after overrides and honor a more specific exception."""
    schema = ConfigSchema()
    schema.define_field("tasks.*.priority", "int")
    schema.define_field("tasks.debug.priority", str)
    text = (
        'tasks.ok.priority: "old"\ntasks.ok.priority: 2\n'
        'tasks.debug.priority: "text"\ntasks.nav.priority: "high"'
    )
    (issue,) = analyze_config(text, schema=schema).diagnostics
    assert (issue.code, issue.expected_type, issue.actual_type) == ("LCL341191", "int", "str")
    assert issue.span is not None and issue.span.start.line == 4
    assert text[issue.span.start.offset : issue.span.end.offset] == '"high"'


def test_nested_reference_keeps_literal_values_and_explicit_unknowns() -> None:
    """Resolve only type positions, including strings inside a parameterized list."""
    schema = ConfigSchema()
    schema.define_field("ids", list["int"])
    schema.define_field("kind", Literal["int"])
    schema.define_field("raw", Any)
    schema.define_field("opaque", TypeDescriptor("unknown"))
    text = 'ids: [1, "bad"]\nkind: "int"\nraw: 2\nopaque: "anything"'
    (issue,) = analyze_config(text, schema=schema).diagnostics
    assert issue.code == "LCL341191" and issue.span
    assert text[issue.span.start.offset : issue.span.end.offset] == '"bad"'
    assert analyze_config("kind: 1", schema=schema).diagnostics[0].code == "LCL341191"


@pytest.mark.parametrize(
    "annotation",
    [" int", "Int", "list[int]", "1 / 0", ForwardRef("Private"), GenericAlias(list, "Private")],
)
def test_unresolved_field_annotations_fail_before_mutation(annotation: object) -> None:
    """Reject unresolved types without disclosing raw text or reserving the path."""
    schema = ConfigSchema()
    with pytest.raises(LclValidationError) as caught:
        schema.define_field("tasks.*.priority", annotation)
    assert caught.value.code == "LCL881251"
    assert "Private" not in str(caught.value)
    assert schema.get_field("tasks.nav.priority") is None
    schema.define_field("tasks.*.priority", int)
    assert not analyze_config("tasks.nav.priority: 3", schema=schema).diagnostics

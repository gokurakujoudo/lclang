"""Exercise field selection and public metadata without loading a configuration."""

import json
from collections.abc import Sequence
from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import cast

import pytest

from lclang.config import ConfigField, ConfigSchema
from lclang.config.analysis.config_schema import get_registered_fields
from lclang.error import ConfigurationErrorCode, DataModelErrorCode, LclValidationError
from lclang.lang.types import TypeDescriptor


def test_seedrail_field_annotations_cover_containers_classes_and_optional_dates() -> None:
    """Read Python types and explicit descriptors without constructing the host dependency."""

    class TaskDependency:
        def __init__(self) -> None:
            raise AssertionError("A rule needs no dependency instance.")

        @property
        def credential(self) -> str:
            raise AssertionError("The schema cannot inspect business objects.")

    schema = ConfigSchema()
    schema.define_field("tasks.*.argv", list[str])
    schema.define_field("tasks.*.priority", int)
    schema.define_field("tasks.*.not_before", datetime | None)
    schema.define_field("tasks.*.timeout", timedelta | None)
    schema.define_field("tasks.*.skip_when", TypeDescriptor("named", name="bool"))
    schema.define_field("tasks.*.expected_exit_codes", list[int] | None)
    schema.define_field("tasks.*.depends", TaskDependency | None)
    for name, annotation in (
        (
            "argv",
            TypeDescriptor("generic", name="list", args=[TypeDescriptor("named", name="str")]),
        ),
        ("priority", TypeDescriptor("named", name="int")),
        ("skip_when", TypeDescriptor("named", name="bool")),
    ):
        field = schema.get_field("tasks.prices." + name)
        assert field is not None and field.type == annotation
    for name, kind, expected in (
        ("not_before", "named", "datetime"),
        ("timeout", "named", "timedelta"),
        ("expected_exit_codes", "generic", "list"),
        ("depends", "instance", "TaskDependency"),
    ):
        field = schema.get_field("tasks.prices." + name)
        assert field is not None and field.type.kind == "union"
        value, empty = field.type.args
        assert (value.kind, value.name) == (kind, expected)
        assert empty.kind == "none"
    assert schema.get_field("tasks.prices.extra") is None


def test_registered_field_snapshot_is_independent_of_later_rules() -> None:
    """Keep all declared candidates when the host adds a new field after analysis."""
    schema = ConfigSchema()
    schema.define_field("tasks.*.priority", int)
    before = get_registered_fields(schema)
    schema.define_field("tasks.nav.argv", list[str])
    assert [field.pattern for field in before] == ["tasks.*.priority"]
    assert [field.pattern for field in get_registered_fields(schema)] == [
        "tasks.*.priority",
        "tasks.nav.argv",
    ]


@pytest.mark.parametrize("exact_first", [True, False])
def test_more_specific_rules_win_in_either_registration_order(exact_first: bool) -> None:
    """Use one wildcard per segment and support names the host discovers before analysis."""
    schema = ConfigSchema()
    concrete = "tasks.结算.argv"
    rules = [(concrete, str), ("tasks.*.argv", list[str]), ("tasks.*.*", int)]
    for path, expected in rules if exact_first else reversed(rules):
        schema.define_field(path, expected)
    field = schema.get_field(concrete)
    assert field is not None and field.pattern == concrete and field.type.name == "str"
    general = schema.get_field("tasks.other.argv")
    assert general is not None and general.pattern == "tasks.*.argv"
    fallback = schema.get_field("tasks.结算.other")
    assert fallback is not None and fallback.pattern == "tasks.*.*"
    assert schema.get_field("tasks.argv") is None
    assert schema.get_field("tasks.region.prices.argv") is None
    assert schema.get_field("other.结算.argv") is None


@pytest.mark.parametrize(
    ("existing", "new"),
    [
        ("tasks.nav.argv", "tasks.nav.argv"),
        ("tasks.*.argv", "tasks.*.argv"),
        ("tasks.*.argv", "tasks.nav.*"),
        ("tasks.nav.*", "*.nav.argv"),
        ("tasks.*.*.x", "tasks.*.region.*"),
    ],
)
def test_equal_priority_overlap_is_rejected_atomically(existing: str, new: str) -> None:
    """Reject collisions even when only some concrete paths would match both rules."""
    schema = ConfigSchema()
    schema.define_field(existing, str)
    before = schema.export_metadata()
    with pytest.raises(LclValidationError) as error:
        schema.define_field(new, int)
    assert error.value.code == ConfigurationErrorCode.E41_FIELD_RULE_CONFLICT
    assert schema.export_metadata() == before


@pytest.mark.parametrize(
    "path",
    [
        "",
        "*.",
        "tasks..argv",
        "tasks.na*.argv",
        "tasks.**.argv",
        "tasks.1.argv",
        "tasks.if.argv",
        "__private",
        "tasks.NONE!",
        "tasks.NEED_OVERRIDE",
        " x",
        None,
    ],
)
def test_invalid_paths_fail_at_registration_and_lookup(path: object) -> None:
    """Follow the language's binding-name rules without accepting partial wildcards."""
    schema = ConfigSchema()
    with pytest.raises(LclValidationError) as error:
        schema.define_field(cast(str, path), str)
    assert error.value.code == ConfigurationErrorCode.E41_INVALID_FIELD_PATTERN
    with pytest.raises(LclValidationError) as error:
        schema.get_field(cast(str, path))
    assert error.value.code == ConfigurationErrorCode.E41_INVALID_FIELD_PATTERN
    assert schema.export_metadata() == {"schema_version": 1, "fields": {}}


def test_get_field_requires_a_concrete_path() -> None:
    """Do not interpret a registered pattern as an actual configuration name."""
    schema = ConfigSchema()
    schema.define_field("*.day", date)
    with pytest.raises(LclValidationError) as error:
        schema.get_field("*.day")
    assert error.value.code == ConfigurationErrorCode.E41_INVALID_FIELD_PATTERN
    field = schema.get_field("伦敦.day")
    assert field is not None and field.type.name == "date"


def test_exported_json_contains_only_public_hints_and_detached_type_metadata() -> None:
    """Keep host values and enum payloads out of the editor's field table."""

    class Queue(StrEnum):
        PRIVATE = "credential:do-not-export"

    hints: list[str | int | float | bool | None] = ["test", 1, 1.5, True, None]
    schema = ConfigSchema()
    schema.define_field(
        "tasks.*.queue",
        Queue,
        description="Execution queue",
        allowed_values=hints,
        default_display="Default queue",
    )
    schema.define_field("tasks.*.argv", list[str])
    hints.clear()
    field = schema.get_field("tasks.nav.queue")
    assert field is not None and field.allowed_values == ("test", 1, 1.5, True, None)
    with pytest.raises(FrozenInstanceError):
        field.description = "changed"  # type: ignore[misc]

    metadata = schema.export_metadata()
    encoded = json.dumps(metadata, allow_nan=False)
    assert "credential" not in encoded
    assert json.loads(encoded) == {
        "schema_version": 1,
        "fields": {
            "tasks.*.argv": {
                "type": {
                    "kind": "generic",
                    "name": "list",
                    "args": [{"kind": "named", "name": "str"}],
                },
                "description": "",
                "allowed_values": [],
                "default_display": None,
            },
            "tasks.*.queue": {
                "type": {"kind": "enum", "name": "Queue"},
                "description": "Execution queue",
                "allowed_values": ["test", 1, 1.5, True, None],
                "default_display": "Default queue",
            },
        },
    }
    fields = cast(dict[str, dict[str, object]], metadata["fields"])
    assert list(fields) == ["tasks.*.argv", "tasks.*.queue"]
    cast(list[object], fields["tasks.*.queue"]["allowed_values"]).append("changed")
    assert json.dumps(schema.export_metadata(), allow_nan=False) == encoded


def test_invalid_metadata_never_formats_or_calls_a_private_object() -> None:
    """Validate all explicit metadata before publishing a new rule."""

    class Private:
        def __repr__(self) -> str:
            raise AssertionError("A private value must never be formatted.")

        def __call__(self) -> None:
            raise AssertionError("Field registration cannot invoke business callbacks.")

    schema = ConfigSchema()
    private = Private()
    for register in (
        lambda: schema.define_field("bad", private),
        lambda: schema.define_field("bad", str, description=cast(str, private)),
        lambda: schema.define_field("bad", str, default_display=cast(str, private)),
        lambda: schema.define_field("bad", str, allowed_values="text"),
        lambda: schema.define_field("bad", str, allowed_values=cast(Sequence[str], [private])),
        lambda: schema.define_field("bad", str, allowed_values=[float("inf")]),
        lambda: ConfigField("bad", cast(TypeDescriptor, private)),
        lambda: ConfigField(
            "bad", TypeDescriptor("none"), allowed_values=cast(tuple[str, ...], ["x"])
        ),
    ):
        with pytest.raises(LclValidationError) as error:
            register()
        assert error.value.code == DataModelErrorCode.E81_INVALID_TYPE_DESCRIPTOR
        assert schema.get_field("bad") is None
    schema.define_field("bad", int)
    assert schema.get_field("bad") is not None

"""Static standard declarations match the public names available in an LCL Frame."""

import builtins
import os
from inspect import Parameter, signature
from pathlib import Path

import pytest

from lclang.lang import LCL_BUILTINS, LCL_ROOT, Frame
from lclang.lang.stdlib import STANDARD_MANIFESTS, get_standard_types
from lclang.lang.stdlib.calendar_namespace import CALENDARS_NAMESPACE
from lclang.lang.types import MemberSpec, TypeDescriptor, TypeEnvironment, TypeSnapshot
from lclang.utils import SnowflakeGenerator
from lclang.utils.calendar import (
    BDCalendar,
    BDCalendarLoader,
    BDCalendarManager,
    BDCalendarMapOperation,
    BDCalendarMapping,
    BuiltinBDCalendarLoader,
    DayType,
    FileSystemHardcodedBDCalendarLoader,
)
from lclang.utils.process_environment import Environment


def get_members(snapshot: TypeSnapshot, owner: str) -> dict[str, MemberSpec]:
    """Read the member table of one declaration."""
    return {member.name: member for member in snapshot.declarations[owner].members}


def test_python_namesakes_do_not_reuse_reviewed_type_identifiers() -> None:
    """Separate unrelated Python types from every simple name in the standard catalog."""
    standard = get_standard_types()
    host = TypeEnvironment(base=standard)
    for name in standard.declarations:
        if "." in name:
            continue
        foreign = type(name, (), {})
        host.define_variable(f"custom_{name}", foreign)
        host.define_class(foreign)
    snapshot = host.freeze()
    for name, declaration in standard.declarations.items():
        assert snapshot.declarations[name] == declaration
        if "." not in name:
            binding = snapshot.bindings[f"custom_{name}"]
            assert binding.type == TypeDescriptor("instance", name=f"host.{name}")


def assert_parameters(target: object, descriptor: TypeDescriptor, *, bound: bool = False) -> None:
    """Compare names and parameter conventions with the actual callable."""
    assert callable(target)
    parameters = list(signature(target).parameters.values())[int(bound) :]
    expected = [
        (
            p.name,
            p.kind.name.lower(),
            p.default is Parameter.empty
            and p.kind not in (Parameter.VAR_POSITIONAL, Parameter.VAR_KEYWORD),
        )
        for p in parameters
    ]
    (declared,) = descriptor.signatures
    assert [(p.name, p.kind, p.required) for p in declared.parameters] == expected


def test_standard_catalog_matches_canonical_bindings_and_namespaces() -> None:
    """A new binding or manifest entry requires a corresponding type declaration."""
    catalog = get_standard_types()
    roots = {**LCL_ROOT.values, **LCL_BUILTINS.values}
    assert set(catalog.bindings) == set(roots)
    assert catalog.bindings["lhs"].type.signatures[0].return_type.name == "str"
    for name, binding in catalog.bindings.items():
        if binding.kind == "function" and len(binding.type.signatures) == 1:
            assert_parameters(roots[name], binding.type)
    for manifest in STANDARD_MANIFESTS:
        namespace = catalog.bindings[manifest.namespace]
        assert namespace.kind == "namespace" and namespace.type.name == manifest.namespace
        members = get_members(catalog, manifest.namespace)
        assert list(members) == [entry.name for entry in manifest.entries]
        for entry in manifest.entries:
            member = members[entry.name]
            assert member.kind == "method"
            if len(member.type.signatures) == 1:
                assert_parameters(entry.value, member.type)
    calendars = get_members(catalog, "calendars")
    assert list(calendars) == list(CALENDARS_NAMESPACE)
    for key, value in CALENDARS_NAMESPACE.items():
        if key == "DayType":
            assert calendars[key].type == TypeDescriptor("enum", name="calendars.DayType")
        elif isinstance(value, BDCalendar):
            assert calendars[key].type == TypeDescriptor("instance", name="BDCalendar")
        else:
            assert_parameters(value, calendars[key].type)
            assert calendars[key].type.signatures[0].return_type.name == "BDCalendar"
    enum_members = get_members(catalog, "calendars.DayType")
    assert {m.name: m.public_value for m in enum_members.values()} == {
        entry.name: entry.value for entry in DayType
    }
    assert all(m.type == calendars["DayType"].type for m in enum_members.values())


@pytest.mark.parametrize(
    "owner",
    [
        BDCalendar,
        BDCalendarMapping,
        BDCalendarMapOperation,
        BDCalendarManager,
        BDCalendarLoader,
        FileSystemHardcodedBDCalendarLoader,
        SnowflakeGenerator,
        Environment,
    ],
)
def test_public_utility_members_and_signatures(owner: type[object]) -> None:
    """Only the common public surface of a returned object is promised."""
    declared = get_members(get_standard_types(), owner.__name__)
    assert {name for name, member in declared.items() if member.kind != "operator"} == {
        name for name in dir(owner) if not name.startswith("_")
    }
    for name, member in declared.items():
        if member.kind == "operator":
            continue
        runtime = getattr(owner, name)
        if callable(runtime):
            assert member.kind == "method"
            if len(member.type.signatures) == 1:
                assert_parameters(runtime, member.type, bound=True)
        elif isinstance(runtime, property):
            assert member.kind == "property"
        else:
            assert member.kind == "attribute"


def test_generic_iterables_and_distinct_fallback_types() -> None:
    """The default enters the result only when an explicit argument supplies it."""
    catalog = get_standard_types()
    items = get_members(catalog, "iter")
    collect = items["collect"].type.signatures[0]
    first, with_default = items["first"].type.signatures
    values = first.parameters[0].type
    assert values == collect.parameters[0].type
    assert values.kind == "union"
    assert [v.name for v in values.args] == ["Iterable", "AsyncIterable"]
    element = TypeDescriptor("typevar", name="T")
    assert all(v.args == (element,) for v in values.args)
    assert collect.return_type == TypeDescriptor("generic", name="list", args=(element,))
    assert first.return_type.args == (element, TypeDescriptor("none"))
    assert with_default.parameters[:-1] == first.parameters
    default = with_default.parameters[-1]
    assert default.name == "default" and default.required
    assert default.type.kind == "typevar" and default.type != element
    assert with_default.return_type.args == (element, default.type)
    data = get_members(catalog, "data")
    lookup, alternate = data["lookup"].type.signatures
    mapping = data["merge"].type.signatures[0].return_type
    assert mapping.name == "Mapping" and mapping == lookup.parameters[0].type
    key, value = mapping.args
    assert lookup.parameters[1].type == key
    assert lookup.return_type.args == (value, TypeDescriptor("none"))
    assert alternate.return_type.args == (value, alternate.parameters[-1].type)


def test_catalog_never_reads_environment_files_or_calendars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dynamic names have a nullable fallback type without access to runtime data."""

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("runtime operation during declaration")

    with monkeypatch.context() as patch:
        patch.setattr(os, "environ", object())
        patch.setattr(builtins, "open", forbidden)
        patch.setattr(Environment, "__getattr__", forbidden)
        patch.setattr(Environment, "get", forbidden)
        patch.setattr(Environment, "field_names", forbidden)
        patch.setattr(Path, "open", forbidden)
        patch.setattr(Frame, "get", forbidden)
        patch.setattr(SnowflakeGenerator, "next_id", forbidden)
        patch.setattr(BDCalendarManager, "use_calendar", forbidden)
        patch.setattr(BuiltinBDCalendarLoader, "load_calendar", forbidden)
        patch.setattr(FileSystemHardcodedBDCalendarLoader, "load_calendar", forbidden)
        catalog = get_standard_types()
    view = catalog.bindings["env"].type
    assert view.kind == "generic" and view.name == "Environment"
    (fallback,) = view.args
    text = TypeDescriptor("named", name="str")
    assert fallback == TypeDescriptor("union", args=(text, TypeDescriptor("none")))
    procedures = get_members(catalog, "Environment")
    simple, explicit = procedures["get"].type.signatures
    assert simple.return_type == fallback
    assert explicit.return_type.args == (text, explicit.parameters[1].type)
    assert procedures["field_names"].type.signatures[0].return_type == TypeDescriptor(
        "generic", name="list", args=(text,)
    )
    extended = TypeEnvironment(base=catalog)
    extended.define_member("Environment", MemberSpec("PORT", TypeDescriptor("named", name="int")))
    assert get_members(extended.freeze(), "Environment")["PORT"].type.name == "int"
    assert "PORT" not in get_members(get_standard_types(), "Environment")
    assert get_standard_types() == catalog


def test_calendar_shift_algebra_and_manager_results_are_awaited_types() -> None:
    """Follow a loader through the manager to a calendar and then a date."""
    catalog = get_standard_types()
    build = catalog.bindings["use_calendar_manager"].type.signatures[0]
    loader = catalog.bindings["use_file_system_hardcoded_calendar_loader"].type.signatures[0]
    assert loader.return_type in build.parameters[0].type.args[0].args
    assert build.return_type.name == "BDCalendarManager"
    manager = get_members(catalog, "BDCalendarManager")
    calendar = TypeDescriptor("instance", name="BDCalendar")
    text = TypeDescriptor("named", name="str")
    none = TypeDescriptor("none")
    use = manager["use_calendar"].type.signatures[0]
    assert use.parameters[1].type.args == (calendar, text, none)
    assert use.return_type == calendar
    assert manager["load_named_calendar"].type.signatures[0].return_type.args == (calendar, none)
    assert manager["cached_calendars"].type.args == (text, calendar)
    assert manager["retire_calendar"].type.signatures[0].return_type.args == (text,)
    actions = get_members(catalog, "BDCalendar")
    operators = {op for op, m in actions.items() if m.kind == "operator"}
    assert operators == {"+", "-", "&", ">>", "~"}
    for symbol in operators:
        (operation,) = actions[symbol].type.signatures
        assert operation.return_type == calendar
        assert [p.type for p in operation.parameters] == ([] if symbol == "~" else [calendar])
    date = TypeDescriptor("named", name="date")
    shift = actions["shift_bd"].type.signatures[0]
    assert [p.type for p in shift.parameters] == [date, TypeDescriptor("named", name="int")]
    assert shift.return_type == actions["prev_bd"].type.signatures[0].return_type == date
    assert (
        actions["get_day_type"].type.signatures[0].return_type
        == get_members(catalog, "calendars")["DayType"].type
    )
    chain = actions["shift_n_days"].type.signatures[0].return_type
    assert chain == TypeDescriptor("instance", name="BDCalendarMapping")
    mapping = get_members(catalog, "BDCalendarMapping")
    assert mapping["map_this_or_next"].type.signatures[0].return_type == chain
    assert mapping["map_date"].type.signatures[0].return_type == date
    assert mapping["map_date_reverse"].type.signatures[0].return_type.args == (date, date)
    assert mapping["as_calendar"].type.signatures[0].return_type == calendar
    assert mapping["operations"].type.args[-1].name == "Ellipsis"


def test_overloaded_builtins_keep_argument_boundaries() -> None:
    """Honor positional-only and keyword-only arguments on native constructors and functions."""
    bindings = get_standard_types().bindings
    one, many = bindings["range"].type.signatures
    assert [p.name for p in one.parameters] == ["stop"]
    assert [(p.name, p.kind, p.required) for p in many.parameters] == [
        ("start", "positional_only", True),
        ("stop", "positional_only", True),
        ("step", "positional_only", False),
    ]
    for name in ("min", "max"):
        ordinary, default, multiple = bindings[name].type.signatures
        assert ordinary.return_type.kind == "typevar"
        assert default.parameters[1].kind == "keyword_only"
        assert default.return_type.args == (ordinary.return_type, default.parameters[1].type)
        assert [p.name for p in multiple.parameters] == ["arg1", "arg2", "args", "key"]
    assert bindings["int"].type.signatures[1].parameters[1].name == "base"
    empty, keywords, *_ = bindings["dict"].type.signatures
    assert [arg.kind for arg in empty.return_type.args] == ["unknown", "unknown"]
    assert keywords.parameters[0].kind == "var_keyword"
    assert {
        form.parameters[0].type.name: form.return_type.name
        for form in bindings["abs"].type.signatures
    } == {
        "bool": "int",
        "int": "int",
        "float": "float",
        "complex": "float",
        "timedelta": "timedelta",
    }
    assert (
        bindings["SnowflakeGenerator"].type.signatures[0].return_type.name == "SnowflakeGenerator"
    )
    assert bindings["recursive"].type.signatures[0].return_type.kind == "callable"


@pytest.mark.asyncio
async def test_calendar_enum_entry_is_a_class_at_runtime_and_in_editor_queries() -> None:
    """Keep the catalog and version 1 metadata stable while projecting the class object."""
    from datetime import date

    from lclang.lang import define_frame, define_module
    from lclang.lang.analysis import AnalysisOptions, analyze_expression
    from lclang.lang.types import export_type_metadata

    module = define_module(
        "day_types",
        {
            "owner": "calendars.DayType",
            "member": "calendars.DayType.BusinessDay",
            "value": "calendars.ALL_WEEKDAYS.get_day_type(day)",
        },
    )
    async with define_frame(module, preset={"day": date(2026, 12, 21)}) as frame:
        assert await frame.get("owner") is DayType
        assert await frame.get("member") is DayType.BusinessDay
        assert await frame.get("value") is DayType.BusinessDay

    catalog = get_standard_types()
    before = export_type_metadata(catalog)
    assert before["schema_version"] == 1
    owner = TypeDescriptor("class", name="calendars.DayType")
    member = TypeDescriptor("enum", name="calendars.DayType")
    options = AnalysisOptions(include_standard_types=False)
    draft = analyze_expression("calendars.Day", environment=catalog, options=options)
    (choice,) = draft.get_completions_at(draft.documents[0].syntax.document.span.end)
    assert choice.label == "DayType" and choice.type == owner
    result = analyze_expression("calendars.DayType", environment=catalog, options=options)
    assert not result.diagnostics and result.expression_types[0].type == owner
    symbol = next(s for s in result.symbols if s.qualified_name == "calendars.DayType")
    assert symbol.type == owner
    assert get_members(catalog, "calendars")["DayType"].type == member
    assert export_type_metadata(catalog) == before

    host = TypeEnvironment(base=catalog)
    host.define_member("calendars", MemberSpec("DayType", member))
    explicit = analyze_expression("calendars.DayType", environment=host.freeze())
    assert explicit.expression_types[0].type == member


def test_python_class_named_after_the_full_calendar_path_stays_separate() -> None:
    """A dynamically named class cannot inherit the calendar enum's members."""
    host = TypeEnvironment(base=get_standard_types())
    host.define_variable("custom", type("calendars.DayType", (), {}))
    snapshot = host.freeze()
    assert snapshot.bindings["custom"].type == TypeDescriptor(
        "instance", name="host.calendars.DayType"
    )
    assert snapshot.declarations["calendars.DayType"].kind == "enum"

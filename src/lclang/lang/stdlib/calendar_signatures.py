"""LCL signatures for the calendar namespace, navigation, mappings and named loading.

Defines ``CALENDAR``, ``MAPPING``, ``DAY_TYPE``, ``DAY_TYPE_ENTRY``, ``DEPENDENCIES``,
``SINGLETON_NAMES``, ``declare_calendars``, ``describe_mapping_steps``,
``declare_navigation``, ``declare_mappings`` and ``declare_loading``.
"""

from lclang.lang.stdlib.signature_types import (
    BOOLEAN,
    DATE,
    ELLIPSIS,
    INTEGER,
    NONE,
    TEXT,
    make_callable,
    make_generic,
    make_method,
    make_positional,
    make_union,
)
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDeclaration,
    TypeDescriptor,
    TypeEnvironment,
)
from lclang.lang.types.python_type_names import DAY_TYPE_NAME

# Unitless references model the common BDCalendar interface and immutable dependency
# IDs. CalendarID is a NewType over str, so LCL callers can pass ordinary text.
CALENDAR = TypeDescriptor("instance", name="BDCalendar")
MAPPING = TypeDescriptor("instance", name="BDCalendarMapping")
DAY_TYPE = TypeDescriptor("enum", name=DAY_TYPE_NAME)
# This unitless catalog entry identifies the standard enum class. Keeping the
# record distinct lets analysis respect host replacements with the same type.
DAY_TYPE_ENTRY = MemberSpec("DayType", DAY_TYPE)
DEPENDENCIES = make_generic("Set", TEXT)

# Unitless names mirror the reviewed calendar namespace. Listing the names here
# avoids inspecting live calendar objects or accidentally publishing new exports.
SINGLETON_NAMES = (
    "ALL_DAYS",
    "ALL_WEEKDAYS",
    "MONDAYS",
    "TUESDAYS",
    "WEDNESDAYS",
    "THURSDAYS",
    "FRIDAYS",
    "SATURDAYS",
    "SUNDAYS",
    "BEGIN_OF_MONTHS",
    "END_OF_MONTHS",
    "BEGIN_OF_YEARS",
    "END_OF_YEARS",
)


def declare_calendars(environment: TypeEnvironment) -> None:
    """Expose factories and a nested enum without creating extra global names.

    :param environment: Destination for the calendar declarations.
    """
    environment.define_type(
        TypeDeclaration(
            DAY_TYPE_NAME,
            "enum",
            members=tuple(
                MemberSpec(name, DAY_TYPE, kind="enum_member", public_value=name)
                for name in ("BusinessDay", "Holiday", "Undefined")
            ),
        )
    )
    dates = ParameterSpec("values", make_union(DATE, TEXT, INTEGER), kind="var_positional")
    indices = ParameterSpec("n", INTEGER, kind="var_positional")
    calendar = ParameterSpec("calendar", CALENDAR)
    classifier = make_callable(DAY_TYPE, make_positional("d", DATE))
    dependencies = make_union(make_callable(DEPENDENCIES), NONE)
    environment.define_namespace(
        "calendars",
        members=(
            DAY_TYPE_ENTRY,
            make_method("at", CALENDAR, dates),
            make_method("nth_day_of_month", CALENDAR, indices),
            make_method("nth_business_day_of_month", CALENDAR, calendar, indices),
            make_method("range_start_days", CALENDAR, calendar),
            make_method("range_end_days", CALENDAR, calendar),
            make_method(
                "def_functional_calendar",
                CALENDAR,
                ParameterSpec("calendar_id", TEXT),
                ParameterSpec("get_day_type_func", classifier),
                ParameterSpec("get_dependency_ids_func", dependencies, required=False),
            ),
            *(MemberSpec(name, CALENDAR) for name in SINGLETON_NAMES),
        ),
    )
    declare_navigation(environment)
    declare_mappings(environment)
    declare_loading(environment)


def describe_mapping_steps() -> tuple[MemberSpec, ...]:
    """Share the mapping builders available on both calendars and mappings.

    :returns: Operations that add a step with an optional calendar.
    """
    calendar = ParameterSpec("calendar", make_union(CALENDAR, NONE), required=False)
    return (
        make_method("map_this_or_next", MAPPING, calendar),
        make_method("map_this_or_prev", MAPPING, calendar),
        make_method("shift_n_days", MAPPING, ParameterSpec("n", INTEGER), calendar),
    )


def declare_navigation(environment: TypeEnvironment) -> None:
    """Describe calendar navigation and algebra at the common interface.

    :param environment: Destination for the calendar class.
    """
    day = ParameterSpec("d", DATE)
    other = ParameterSpec("another", CALENDAR)
    bases = make_generic("tuple", CALENDAR, ELLIPSIS)
    environment.define_class(
        "BDCalendar",
        members=(
            MemberSpec("calendar_id", TEXT),
            make_method("get_day_type", DAY_TYPE, day),
            make_method("next_bd", DATE, day),
            make_method("prev_bd", DATE, day),
            make_method("this_or_next_bd", DATE, day),
            make_method("this_or_prev_bd", DATE, day),
            make_method("shift_bd", DATE, day, ParameterSpec("n", INTEGER)),
            make_method(
                "gen_year", make_generic("dict", DATE, DAY_TYPE), ParameterSpec("year", INTEGER)
            ),
            make_method("get_dependency_ids", DEPENDENCIES),
            *(
                make_method(name, CALENDAR, other)
                for name in ("union", "minus", "intersect", "fallback")
            ),
            *(make_method(name, CALENDAR) for name in ("revert", "business_days", "holidays")),
            make_method("base_union_calendars", bases),
            make_method("base_intersect_calendars", bases),
            make_method("base_fallback_calendars", bases),
            *describe_mapping_steps(),
        ),
    )
    for symbol in ("+", "-", "&", ">>"):
        environment.define_operator("BDCalendar", symbol, (CallableSignature((other,), CALENDAR),))
    environment.define_operator("BDCalendar", "~", (CallableSignature((), CALENDAR),))


def declare_mappings(environment: TypeEnvironment) -> None:
    """Distinguish a mapping chain from the operations stored in it.

    :param environment: Destination for mapping and operation declarations.
    """
    operation = TypeDescriptor("instance", name="BDCalendarMapOperation")
    calendar = ParameterSpec("calendar", CALENDAR)
    common = (
        MemberSpec("base_calendar", CALENDAR),
        MemberSpec("mapped_dates", make_generic("Mapping", DATE, DATE)),
        make_method("map_date", DATE, ParameterSpec("base_date", DATE)),
        make_method(
            "map_date_reverse",
            make_generic("tuple", DATE, DATE),
            ParameterSpec("target_date", DATE),
        ),
        make_method("get_dependency_ids", DEPENDENCIES),
        make_method(
            "validate_displacement",
            DATE,
            ParameterSpec("source", DATE),
            ParameterSpec("target", DATE),
        ),
    )
    environment.define_class(
        "BDCalendarMapOperation",
        members=(*common, make_method("with_base_calendar", operation, calendar)),
    )
    environment.define_class(
        "BDCalendarMapping",
        members=(
            *common,
            MemberSpec("operations", make_generic("tuple", operation, ELLIPSIS)),
            MemberSpec("has_applied", BOOLEAN, kind="property"),
            make_method("with_base_calendar", MAPPING, calendar),
            make_method("apply", MAPPING, calendar),
            make_method(
                "as_calendar",
                CALENDAR,
                ParameterSpec("calendar_id", make_union(TEXT, NONE), required=False),
            ),
            *describe_mapping_steps(),
        ),
    )


def declare_loading(environment: TypeEnvironment) -> None:
    """Describe manager construction, cache inspection, loading and retirement.

    :param environment: Destination for loader and manager declarations.
    """
    loader = TypeDescriptor("instance", name="BDCalendarLoader")
    file_loader = TypeDescriptor("instance", name="FileSystemHardcodedBDCalendarLoader")
    manager = TypeDescriptor("instance", name="BDCalendarManager")
    path = TypeDescriptor("named", name="Path")
    identifier = ParameterSpec("calendar_id", TEXT)
    optional = make_union(CALENDAR, NONE)
    load = make_method("load_calendar", optional, identifier, ParameterSpec("manager", manager))
    environment.define_class("BDCalendarLoader", members=(load,))
    environment.define_class(
        "FileSystemHardcodedBDCalendarLoader",
        members=(MemberSpec("hardcoded_calendar_dir", path), load),
    )
    environment.define_class(
        "BDCalendarManager",
        members=(
            MemberSpec("loaders", make_generic("tuple", loader, ELLIPSIS)),
            MemberSpec("cached_calendars", make_generic("Mapping", TEXT, CALENDAR)),
            make_method(
                "use_calendar",
                CALENDAR,
                identifier,
                ParameterSpec("fallback", make_union(CALENDAR, TEXT, NONE), required=False),
            ),
            make_method("load_named_calendar", optional, identifier),
            make_method(
                "retire_calendar",
                DEPENDENCIES,
                identifier,
                ParameterSpec("replace_by", optional, required=False),
            ),
        ),
    )
    directory = ParameterSpec("hardcoded_calendar_dir", make_union(path, TEXT))
    loaders = ParameterSpec("loaders", make_generic("Iterable", make_union(loader, file_loader)))
    environment.define_function(
        "use_calendar_manager", signatures=(CallableSignature((loaders,), manager),)
    )
    environment.define_function(
        "use_file_system_hardcoded_calendar_loader",
        signatures=(CallableSignature((directory,), file_loader),),
    )

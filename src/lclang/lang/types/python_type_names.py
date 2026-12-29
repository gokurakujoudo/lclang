"""Choose identifiers for annotations and explicit Python class registrations.

Defines ``read_class_name``, ``read_type_identifier``, ``STANDARD_CLASSES``,
``STANDARD_NAMESPACES``, ``DAY_TYPE_NAME`` and ``check_class_origins``.
"""

from inspect import getattr_static
from typing import cast
from weakref import ref

from lclang.error import DataModelErrorCode
from lclang.lang.types.declaration_validation import require_declaration
from lclang.utils.calendar import (
    BDCalendar,
    BDCalendarLoader,
    BDCalendarManager,
    BDCalendarMapOperation,
    BDCalendarMapping,
    DayType,
    FileSystemHardcodedBDCalendarLoader,
)
from lclang.utils.process_environment import Environment
from lclang.utils.snowflake_id import SnowflakeGenerator

# The unitless identifiers match the class and namespace declarations in the standard
# catalog. Check class identity without hashing or comparing a host's metaclass.
STANDARD_CLASSES: dict[str, type] = {
    cls.__name__: cls
    for cls in (
        BDCalendar,
        BDCalendarLoader,
        BDCalendarManager,
        BDCalendarMapOperation,
        BDCalendarMapping,
        Environment,
        FileSystemHardcodedBDCalendarLoader,
        SnowflakeGenerator,
    )
}
STANDARD_NAMESPACES = frozenset(("calendars", "data", "iter", "json", "text"))

# The calendar namespace publishes this unitless identifier for the nested enum.
# Use it for Python references too so registration order cannot split its identity.
DAY_TYPE_NAME = "calendars.DayType"


def read_class_name(cls: type) -> str:
    """Bypass any replacement name property on a host metaclass.

    :param cls: Class whose declared name identifies the type.
    :returns: The name stored by Python itself.
    """
    return cast(str, getattr_static(type, "__name__").__get__(cls))


def read_type_identifier(cls: type) -> str:
    """Separate a host class from a standard declaration with the same short name.

    :param cls: Python class selected by the host.
    :returns: Nominal identifier shared by declarations and all references to the class.
    """
    if cls is DayType:
        return DAY_TYPE_NAME
    name = read_class_name(cls)
    if (
        name == DAY_TYPE_NAME
        or name in STANDARD_NAMESPACES
        or STANDARD_CLASSES.get(name, cls) is not cls
    ):
        return f"host.{name}"
    return name


def check_class_origins(
    existing: dict[str, ref[type]], classes: list[tuple[str, type]]
) -> dict[str, ref[type]]:
    """Check a whole registration before publishing any of its classes.

    Compare identities without calling host equality or hashing methods. An expired
    reference still reserves its identifier because a snapshot can keep using it.

    :param existing: Weak references from previous registrations and the base.
    :param classes: Classes identified while reading this registration.
    :returns: Validated additions to publish after the binding or declaration succeeds.
    :raises LclValidationError: If distinct Python classes claim one identifier.
    """
    additions: dict[str, ref[type]] = {}
    for name, cls in classes:
        previous = additions.get(name, existing.get(name))
        require_declaration(
            previous is None or previous() is cls,
            "different Python classes claim the same type identifier",
            DataModelErrorCode.E81_TYPE_DECLARATION_CONFLICT,
        )
        additions[name] = ref(cls)
    return additions

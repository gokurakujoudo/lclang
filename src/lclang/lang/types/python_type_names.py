"""Choose identifiers for annotations and explicit Python class registrations.

Defines ``read_class_name``, ``read_type_identifier``, ``STANDARD_CLASSES`` and
``STANDARD_NAMESPACES``.
"""

from inspect import getattr_static
from typing import cast

from lclang.utils.calendar import (
    BDCalendar,
    BDCalendarLoader,
    BDCalendarManager,
    BDCalendarMapOperation,
    BDCalendarMapping,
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
    name = read_class_name(cls)
    if name in STANDARD_NAMESPACES or STANDARD_CLASSES.get(name, cls) is not cls:
        return f"host.{name}"
    return name

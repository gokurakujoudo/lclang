"""Track independent sources of type information for an arrow parameter.

Defines ``BUILTIN_MEMBERS``, ``ParameterEvidence``, ``combine_requirements``,
``index_member_owners`` and ``infer_receiver``.
"""

from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from lclang.lang.analysis.member_resolution import expand_literals
from lclang.lang.analysis.operator_inference import get_builtin_name
from lclang.lang.analysis.type_compatibility import NONE, UNKNOWN, get_alternatives, make_union
from lclang.lang.analysis.type_matching import OPEN_KINDS, accepts_type
from lclang.lang.types import TypeDeclaration, TypeDescriptor

# Unitless member names come only from these fixed standard Python classes.
# They rule out impossible structural matches without inspecting a host object.
BUILTIN_MEMBERS = {
    cls.__name__: frozenset(type.__dir__(cls))
    for cls in (
        bool,
        int,
        float,
        complex,
        Decimal,
        date,
        datetime,
        time,
        timedelta,
        str,
        bytes,
        bytearray,
        list,
        tuple,
        set,
        frozenset,
        dict,
        range,
        slice,
    )
}


@dataclass(slots=True)
class ParameterEvidence:
    """Collect observations separately from requirements imposed by the body.

    :param receiver: The only declared owner of all required members, when unique.
    :param members: Member names used on this parameter in the body.
    :param allow_none: Whether every access on this parameter is null-safe.
    :param observations: Counts of current concrete argument types across call sites.
    :param requirements: Counts of expected types from declared call signatures.
    """

    receiver: TypeDescriptor = UNKNOWN
    members: frozenset[str] = frozenset()
    allow_none: bool = True
    observations: Counter[TypeDescriptor] = field(default_factory=Counter[TypeDescriptor])
    requirements: Counter[TypeDescriptor] = field(default_factory=Counter[TypeDescriptor])

    def update(self, value: TypeDescriptor, delta: int, required: bool) -> None:
        """Add or retract one contribution when a dependent call changes.

        :param value: Type contributed by the call.
        :param delta: One for adding and minus one for removing a contribution.
        :param required: Whether a declared parameter requires this type.
        """
        if value == UNKNOWN:
            return
        evidence = self.requirements if required else self.observations
        evidence[value] += delta
        if not evidence[value]:
            del evidence[value]

    def infer_parameter(
        self, default: TypeDescriptor, declarations: Mapping[str, TypeDeclaration] | None = None
    ) -> TypeDescriptor:
        """Prefer declared constraints, then actual inputs, then a structural hint.

        :param default: Static type of the default expression, or unknown.
        :param declarations: Frozen evidence for nominal inheritance.
        :returns: A combined input type for this parameter.
        """
        if self.requirements:
            return combine_requirements(self.requirements, declarations)
        seen = [default, *self.observations] if default != UNKNOWN else self.observations
        candidates = [
            item
            for value in seen
            for item in get_alternatives(value)
            if self.supports_members(item)
        ]
        return make_union(candidates) if candidates else self.receiver

    def supports_members(self, value: TypeDescriptor) -> bool:
        """Reject only a known builtin missing a member required by the arrow.

        :param value: An observed input alternative, including a literal or null.
        :returns: Whether the receiver may support the operations in the body.
        """
        for option in expand_literals(value):
            if option == NONE and not self.allow_none:
                return False
            available = BUILTIN_MEMBERS.get(get_builtin_name(option))
            if available is not None and not self.members.issubset(available):
                return False
        return True


def combine_requirements(
    requirements: Collection[TypeDescriptor],
    declarations: Mapping[str, TypeDeclaration] | None = None,
) -> TypeDescriptor:
    """Keep alternatives admitted by every simultaneous use of the parameter.

    :param requirements: Nonempty set of distinct types required by the body.
    :param declarations: Frozen evidence for nominal inheritance.
    :returns: Common input types, retaining conflicting alternatives for diagnostics
        when no declared type satisfies all the requirements.
    """
    if len(requirements) == 1:
        return next(iter(requirements))
    candidates: list[TypeDescriptor] = []
    for expected in requirements:
        for item in get_alternatives(expected):
            if item.kind == "literal":
                candidates.extend(TypeDescriptor("literal", literals=(v,)) for v in item.literals)
            elif item.kind not in OPEN_KINDS:
                candidates.append(item)
    common = [
        value
        for value in dict.fromkeys(candidates)
        if all(accepts_type(value, t, declarations) for t in requirements)
    ]
    return make_union(common or requirements)


def index_member_owners(
    declarations: Mapping[str, TypeDeclaration],
) -> dict[str, set[str]]:
    """Index class members once per analysis without inspecting host values.

    :param declarations: Visible class, enum and namespace declarations.
    :returns: Possible instance owners of each member spelling.
    """
    owners: dict[str, set[str]] = {}
    for declaration in declarations.values():
        if declaration.kind == "class":
            for member in declaration.members:
                owners.setdefault(member.name, set()).add(declaration.name)
    return owners


def infer_receiver(members: set[str], owners: Mapping[str, set[str]]) -> TypeDescriptor:
    """Use a class name only when every access supports that single candidate.

    :param members: Nonempty set of member names accessed on the parameter.
    :param owners: Class names indexed by public member spelling.
    :returns: A unique instance type or unknown while multiple classes fit.
    """
    possible = (owners.get(name, set[str]()) for name in members)
    candidates = next(possible).intersection(*possible)
    if len(candidates) == 1:
        return TypeDescriptor("instance", name=next(iter(candidates)))
    return UNKNOWN

"""Track independent sources of type information for an arrow parameter.

Defines ``ParameterEvidence``, ``index_member_owners`` and ``infer_receiver``.
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

from lclang.lang.analysis.type_compatibility import UNKNOWN, make_union
from lclang.lang.types import TypeDeclaration, TypeDescriptor


@dataclass(slots=True)
class ParameterEvidence:
    """Collect observations separately from requirements imposed by the body.

    :param receiver: The only declared owner of all required members, when unique.
    :param observations: Counts of current concrete argument types across call sites.
    :param requirements: Counts of expected types from declared call signatures.
    """

    receiver: TypeDescriptor = UNKNOWN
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

    def infer_parameter(self, default: TypeDescriptor) -> TypeDescriptor:
        """Prefer declared constraints, then actual inputs, then a structural hint.

        :param default: Static type of the default expression, or unknown.
        :returns: A combined input type for this parameter.
        """
        if self.requirements:
            return make_union(self.requirements)
        if default != UNKNOWN:
            return make_union((default, *self.observations))
        if self.observations:
            return make_union(self.observations)
        return self.receiver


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

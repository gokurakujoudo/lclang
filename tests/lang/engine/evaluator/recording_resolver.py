"""Strict name resolution for expression order and short-circuit tests."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from lclang.lang.common.identifiers import VarName
from lclang.lang.common.source_location import SourceSpan


@dataclass
class RecordingResolver:
    """Fail on unexpected reads while retaining each attempted lookup."""

    values: Mapping[str, object]
    names: list[VarName] = field(default_factory=list[VarName], init=False)

    async def resolve(self, name: VarName, *, span: SourceSpan) -> object:
        self.names.append(name)
        return self.values[str(name)]

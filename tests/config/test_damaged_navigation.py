"""Check navigation across a missing argument and later declarations."""

from enum import StrEnum

import pytest

from lclang.config import analyze_config
from lclang.lang.types import TypeEnvironment


class TaskState(StrEnum):
    """Supply one real enum member to distinguish from a local name."""

    SUCCESS = "ok"


class TaskReference:
    """Describe the task API without executing it."""

    def require(self, state: TaskState) -> bool:
        """Reject any attempt to run business logic during analysis."""
        raise AssertionError


def test_broken_call_never_binds_a_member_to_a_local_variable() -> None:
    """Recover a complete callee and member and leave later statements available."""
    text = "SUCCESS: 'wrong'\n" "q: prices.require(TaskState.SUCCESS, ,x=2)\n" "last: SUCCESS"
    types = TypeEnvironment()
    types.define_enum("TaskState", TaskState)
    types.define_class(TaskReference)
    types.define_variable("prices", TaskReference)
    for catalog in (types.freeze(), None):
        result = analyze_config(text, environment=catalog)
        position = result.documents[0].syntax.source.get_position_at
        real = result.find_definition_at(position(text.index(".SUCCESS") + 1))
        if catalog is None:
            assert real is None
        else:
            assert real and real.qualified_name == "TaskState.SUCCESS" and real.span is None
            method = result.find_definition_at(position(text.index("require")))
            assert method and method.qualified_name == "TaskReference.require"
            assert len(result.diagnostics) == 1
            assert result.diagnostics[0].code == "LCL121491"
        (ref,) = result.find_references_of(position(0))
        assert ref.span.start == position(text.rindex("SUCCESS"))
        assert result.find_definition_at(position(text.index("x="))) is None
        assert all(r.name != "x" for r in result.references)


@pytest.mark.parametrize("separator", [".$", ".@", "?.$", "?.@", ".$$", ".@+"])
def test_interrupted_members_do_not_reference_an_unrelated_field(separator: str) -> None:
    """Recovery must carry the receiver boundary across rejected regions."""
    text = f"SUCCESS: 'wrong'\nq: prices.require(TaskState{separator}SUCCESS, ,x=2)\nlast: SUCCESS"
    result = analyze_config(text)
    position = result.documents[0].syntax.source.get_position_at
    assert result.find_definition_at(position(text.index("SUCCESS,"))) is None
    (ref,) = result.find_references_of(position(0))
    assert ref.span.start == position(text.rindex("SUCCESS"))

"""Check how annotations and explicit host declarations affect the standard catalog."""

from datetime import date

import pytest

from lclang.lang.analysis import AnalysisOptions, analyze_expression
from lclang.lang.stdlib import get_standard_types
from lclang.lang.types import MemberSpec, TypeDescriptor, TypeEnvironment, TypeSnapshot
from lclang.utils.calendar import BDCalendar


def check_calendar(owner: str, snapshot: TypeSnapshot) -> None:
    """Check the result, diagnostic range and completions for one calendar."""
    valid = analyze_expression(f"{owner}.shift_bd(day, -1)", environment=snapshot)
    assert not valid.diagnostics
    assert valid.expression_types[0].type == TypeDescriptor("named", name="date")
    source = f'{owner}.shift_bd(day, "bad")'
    invalid = analyze_expression(source, environment=snapshot)
    (issue,) = invalid.diagnostics
    assert issue.code == "LCL152191" and issue.span
    assert (issue.expected_type, issue.actual_type) == ("int", "str")
    assert source[issue.span.start.offset : issue.span.end.offset] == '"bad"'
    draft = analyze_expression(f"{owner}.sh", environment=snapshot)
    cursor = draft.documents[0].syntax.document.span.end
    assert {item.label for item in draft.get_completions_at(cursor)} == {
        "shift_bd",
        "shift_n_days",
    }


@pytest.mark.parametrize("extend_standard", [False, True])
def test_calendar_annotations_keep_standard_methods(extend_standard: bool) -> None:
    """Both the builtin and host calendar retain the reviewed interface."""
    host = TypeEnvironment(base=get_standard_types() if extend_standard else None)
    host.define_variable("day", date)
    check_calendar("calendars.ALL_WEEKDAYS", host.freeze())
    host.define_variable("my_cal", BDCalendar)
    snapshot = host.freeze()
    for environment in (snapshot, TypeEnvironment(base=snapshot).freeze()):
        check_calendar("calendars.ALL_WEEKDAYS", environment)
        check_calendar("my_cal", environment)
        result = analyze_expression(
            "my_cal.shift_bd(day, -1)",
            environment=environment,
            options=AnalysisOptions(include_standard_types=False),
        )
        assert not result.diagnostics
        assert result.expression_types[0].type.kind == ("named" if extend_standard else "unknown")


def test_explicit_empty_and_partial_classes_replace_inferred_calendar_declarations() -> None:
    """An explicit class or member wins even in a child of the original environment."""
    host = TypeEnvironment()
    host.define_variable("my_cal", BDCalendar)
    original = host.freeze()
    empty = TypeEnvironment(base=original)
    empty.define_class("BDCalendar")
    empty.define_variable("other", BDCalendar)
    inherited = TypeEnvironment(base=empty.freeze())
    inherited.define_variable("third", BDCalendar)
    hidden = analyze_expression("third.shift_bd", environment=inherited.freeze())
    assert not hidden.diagnostics and hidden.expression_types[0].type.kind == "unknown"
    edited = TypeEnvironment(base=original)
    edited.define_member("BDCalendar", MemberSpec("market", TypeDescriptor("named", name="str")))
    changed = analyze_expression(
        "(my_cal.market, calendars.ALL_WEEKDAYS.shift_bd)", environment=edited.freeze()
    )
    assert changed.expression_types[0].type.args[0].name == "str"
    assert [issue.code for issue in changed.diagnostics] == ["LCL151321"]
    unchanged = analyze_expression("my_cal.shift_bd", environment=original)
    assert unchanged.expression_types[0].type.kind == "callable"


@pytest.mark.parametrize("extend_standard", [False, True])
def test_calendar_namesakes_have_separate_members(extend_standard: bool) -> None:
    """A host class can coexist with its namesake without sharing methods."""
    foreign = type("BDCalendar", (), {"__annotations__": {"market": str}})
    host = TypeEnvironment(base=get_standard_types() if extend_standard else None)
    host.define_variable("day", date)
    host.define_variable("real", BDCalendar)
    host.define_variable("other", foreign)
    snapshot = host.freeze()
    no_method = analyze_expression("other.shift_bd", environment=snapshot)
    assert not no_method.diagnostics and no_method.expression_types[0].type.kind == "unknown"
    check_calendar("real", snapshot)
    host.define_class(foreign)
    result = analyze_expression(
        "(other.market, other.shift_bd, real.market)", environment=host.freeze()
    )
    assert result.expression_types[0].type.args[0].name == "str"
    assert [issue.code for issue in result.diagnostics] == ["LCL151321", "LCL151321"]
    mismatch = analyze_expression("real.union(other)", environment=host.freeze())
    (issue,) = mismatch.diagnostics
    assert issue.code == "LCL152191"
    assert (issue.expected_type, issue.actual_type) == ("BDCalendar", "host.BDCalendar")

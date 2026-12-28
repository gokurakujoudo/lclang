"""Public contracts, lexical evidence and type diagnostics for standalone analysis."""

from dataclasses import replace
from datetime import date
from typing import Any, Literal

import pytest

from lclang.error import LclValidationError
from lclang.lang import SourceName, SourceOrigin, SourcePosition, parse_expression_tolerant
from lclang.lang.analysis import AnalysisOptions, analyze_expression
from lclang.lang.analysis.inference_state import describe_type
from lclang.lang.stdlib import get_standard_types
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
)


def test_catalog_bindings_are_not_repeated_when_inherited_by_the_host() -> None:
    """Keep one record when both inputs declare the same standard binding."""
    standard = get_standard_types()
    host = TypeEnvironment(base=standard)
    result = analyze_expression("len", environment=host.freeze())
    assert len(result.symbols) == len(standard.bindings)


def test_queries_distinguish_empty_space_unknown_and_independent_occurrences() -> None:
    """Equal numeric literals retain different positions, types and physical offsets."""
    text = '  [True, 1, 1.0, f"🐈{missing}"]  '
    syntax = parse_expression_tolerant(text, revision="b2")
    result = analyze_expression(syntax, revision="b2", origin=syntax.origin)
    assert result.documents[0].syntax is syntax
    assert result.get_type_at(syntax.source.get_position_at(0)) is None
    assert result.get_type_at(syntax.source.get_position_at(len(text))) is None
    for token, expected in (
        ("True", "bool"),
        ("1,", "int"),
        ("1.0", "float"),
        ("missing", "Unknown"),
        ("🐈", "str"),
        ("[", "list[bool | int | float | str]"),
    ):
        value = result.get_type_at(syntax.source.get_position_at(text.index(token)))
        assert value is not None and describe_type(value) == expected
    (issue,) = result.diagnostics
    assert issue.code == "LCL151311" and issue.document_id == 0
    assert issue.span and issue.span.start.offset == text.index("missing")
    assert issue.span.snapshot is None
    for document_id in (-1, 1, True):
        with pytest.raises(LclValidationError, match="document") as caught:
            result.get_type_at(SourcePosition(1, 1, 0), document_id=document_id)
        assert caught.value.code == "LCL882311"
    with pytest.raises(LclValidationError):
        result.get_type_at(SourcePosition(1, 2, 0))


def test_reject_conflicting_snapshots_and_invalid_inputs() -> None:
    """Caller mistakes raise validation errors, while source failures are data."""
    syntax = parse_expression_tolerant("1", revision="abc")
    with pytest.raises(LclValidationError) as kind:
        analyze_expression(replace(syntax, kind="config"))
    assert kind.value.code == "LCL156151"
    with pytest.raises(LclValidationError) as conflict:
        analyze_expression(syntax, revision="newer")
    assert conflict.value.code == "LCL156241"
    with pytest.raises(LclValidationError):
        analyze_expression(syntax, origin=SourceOrigin(SourceName("wrong")))
    invalid: Any = 1
    with pytest.raises(LclValidationError):
        analyze_expression(syntax, version=invalid)
    with pytest.raises(LclValidationError):
        analyze_expression(syntax, revision=invalid)
    with pytest.raises(LclValidationError):
        analyze_expression(syntax, options=invalid)
    with pytest.raises(LclValidationError):
        analyze_expression("1", environment=invalid)
    with pytest.raises(LclValidationError) as flag:
        AnalysisOptions(strict_enums=invalid)
    assert flag.value.code == "LCL156191"
    result = analyze_expression("value +")
    assert result.diagnostics and result.diagnostics[0].document_id == 0
    assert result.references[0].name == "value"
    assert not analyze_expression("").expression_types


def test_catalog_overlay_and_hidden_names_remain_static() -> None:
    """Host declarations override the standard catalog before inference."""
    host = TypeEnvironment()
    host.define_variable("len", date)
    host.define_variable("env.PORT", int)
    snapshot = host.freeze()
    result = analyze_expression("(len, env.PORT, env.OTHER)", environment=snapshot)
    assert not result.diagnostics
    assert describe_type(result.expression_types[0].type) == "tuple[date, int, str | None]"
    muted = analyze_expression("len", options=AnalysisOptions(include_standard_types=False))
    assert [d.code for d in muted.diagnostics] == ["LCL151311"]
    assert not muted.symbols
    assert analyze_expression("len").expression_types[0].type.kind == "callable"


def test_host_members_keep_receiver_identity_and_specialize_self() -> None:
    """Bind generic members, recursive properties and declared class methods."""
    calls: list[str] = []

    class Item[T]:
        value: T

        @property
        def danger(self) -> int:
            calls.append("getter")
            return 0

    variable = TypeDescriptor("typevar", name="T")
    self_type = TypeDescriptor("self")
    signature = CallableSignature([ParameterSpec("x", variable)], self_type)
    host = TypeEnvironment()
    host.define_class(
        Item,
        members=[
            MemberSpec("clone", TypeDescriptor("callable", signatures=[signature]), kind="method"),
            MemberSpec("ref", TypeDescriptor("generic", name="list", args=(variable,))),
            MemberSpec("maybe", TypeDescriptor("union", args=(variable, TypeDescriptor("none")))),
        ],
    )
    host.define_variable("item", Item[str])
    host.define_variable("maybe", Item[str] | None)
    host.define_variable("cls", TypeDescriptor("class", name="Item"))
    result = analyze_expression(
        "(item.value, item.danger, item.danger, item.clone, item.ref, "
        "item.maybe, cls.clone, maybe?.value ?? 0)",
        environment=host.freeze(),
    )
    assert not result.diagnostics and calls == []
    args = result.expression_types[0].type.args
    assert [describe_type(v) for v in args] == [
        "str",
        "int",
        "int",
        "callable",
        "list[str]",
        "str | None",
        "callable",
        "str | int",
    ]
    clone = args[3].signatures[0]
    assert clone.return_type.name == "Item" and clone.return_type.args[0].name == "str"
    assert clone.parameters[0].type.name == "str"
    assert args[6].signatures[0].return_type.kind == "instance"
    identities = [r.symbol_id for r in result.references if r.name == "danger"]
    assert len(identities) == 2 and identities[0] == identities[1] is not None
    (error,) = analyze_expression("item.absent", environment=host.freeze()).diagnostics
    assert error.code == "LCL151321" and error.actual_type == "Item[str]"
    assert error.span and error.span.start.column == 6


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 if True else 's'", "int | str"),
        ("1 and False or 's'", "int | bool | str"),
        ("None ?? 3", "int"),
        ("0 ?? 's'", "int"),
        ("1 < 2", "bool"),
        ("True + True", "int"),
        ("-2 ** 2", "int"),
        ("None?.a", "None"),
        ("assert(4)", "int"),
        ("try: 1 except: 'fallback' finally: 2", "int | str"),
        ("with 1 as x: 2", "int"),
        ("(x) -> x", "callable"),
    ],
)
def test_propagate_operands_without_evaluating_them(text: str, expected: str) -> None:
    """Boolean expressions can return operands, and coalescing removes only null."""
    result = analyze_expression(text)
    assert not result.diagnostics
    assert describe_type(result.expression_types[0].type) == expected


def test_opaque_and_unsupported_inputs() -> None:
    """Unknown evidence is distinct from an incompatible operand."""

    class Opaque:
        pass

    host = TypeEnvironment()
    host.define_variable("value", Opaque)
    host.define_variable("number", Literal[1, 2])
    host.define_variable("nullable", Literal[None])
    snapshot = host.freeze()
    opaque = analyze_expression(
        "value.member", environment=snapshot, options=AnalysisOptions(report_unknown_types=True)
    )
    assert opaque.expression_types[0].type.kind == "unknown"
    (info,) = opaque.diagnostics
    assert info.severity == "information" and info.code == "LCL154391"
    assert (
        analyze_expression("number + 1", environment=snapshot).expression_types[0].type.name
        == "int"
    )
    assert (
        analyze_expression("nullable?.x", environment=snapshot).expression_types[0].type.kind
        == "none"
    )
    assert not analyze_expression("value + 2", environment=snapshot).diagnostics
    unknown = analyze_expression("'opaque'.other")
    assert unknown.expression_types[0].type.kind == "unknown"
    assert not unknown.diagnostics
    (issue,) = analyze_expression("1 + 'x'").diagnostics
    assert issue.code == "LCL153191" and issue.span and issue.span.start.column == 1
    (missing,) = analyze_expression("None.x").diagnostics
    assert missing.code == "LCL151321"


def test_safe_proxy_and_record_access_follow_distinct_runtime_rules() -> None:
    """An existing flat namespace tolerates a missing safe descendant."""
    host = TypeEnvironment()
    host.define_variable("tasks.first.code", int)
    snapshot = host.freeze()
    result = analyze_expression("tasks?.other?.code ?? 0", environment=snapshot)
    assert not result.diagnostics and result.expression_types[0].type.name == "int"
    for text in ("other?.code", "tasks.other", "tasks['other']"):
        (issue,) = analyze_expression(text, environment=snapshot).diagnostics
        assert issue.code == "LCL151311"
    (issue,) = analyze_expression("{x=1}?.other").diagnostics
    assert issue.code == "LCL151321"

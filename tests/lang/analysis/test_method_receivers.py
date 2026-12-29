"""Compare instance method signatures with Python calls from a Frame."""

from enum import StrEnum
from typing import Self, overload

import pytest

from lclang.config import analyze_config, parse_config_tolerant
from lclang.error import LclEvaluationError
from lclang.lang import define_frame, define_module, parse_expression_tolerant
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import MemberSpec, TypeDescriptor, TypeEnvironment, TypeSnapshot


class TaskState(StrEnum):
    """Expose the one success state accepted by the test task."""

    SUCCESS = "success"


class Ref:
    """Return the receiver or a selected key when the Frame calls a method."""

    def require(self, required: TaskState) -> Self:
        assert required is TaskState.SUCCESS
        return self

    def select(self, /, name: str) -> str:
        return name

    @overload
    def choose(self, key: int) -> int: ...
    @overload
    def choose(self, key: str) -> str: ...
    def choose(self, key: int | str) -> int | str:
        return key


@pytest.fixture(scope="module")
def catalog() -> TypeSnapshot:
    """Publish the class and an instance under separate names."""
    environment = TypeEnvironment()
    environment.define_class(Ref)
    environment.define_variable("Ref", type[Ref])
    environment.define_variable("prices", Ref)
    environment.define_enum("TaskState", TaskState)
    return environment.freeze()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source",
    [
        "Ref.require(prices, TaskState.SUCCESS)",
        "Ref.require(self=prices, required=TaskState.SUCCESS)",
        "prices.require(TaskState.SUCCESS)",
    ],
)
async def test_instance_identity(source: str, catalog: TypeSnapshot) -> None:
    """The supplied or bound receiver determines Self in both call forms."""
    result = analyze_expression(source, environment=catalog)
    prices = Ref()
    preset: dict[str, object] = {"Ref": Ref, "TaskState": TaskState, "prices": prices}
    async with define_frame(define_module("test", {"value": source}), preset=preset) as frame:
        assert await frame.get("value") is prices
    assert not result.diagnostics
    assert result.expression_types[0].type == catalog.bindings["prices"].type


@pytest.mark.asyncio
async def test_missing_receiver(catalog: TypeSnapshot) -> None:
    """The enum value occupies the receiver slot, leaving required empty."""
    source = "Ref.require(TaskState.SUCCESS)"
    result = analyze_expression(source, environment=catalog)
    preset: dict[str, object] = {"Ref": Ref, "TaskState": TaskState}
    async with define_frame(define_module("test", {"value": source}), preset=preset) as frame:
        with pytest.raises(LclEvaluationError) as failure:
            await frame.get("value")
    assert isinstance(failure.value.__cause__, TypeError)
    assert "required" in str(failure.value.__cause__)
    assert {issue.code for issue in result.diagnostics} == {"LCL152271", "LCL152191"}


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Ref.choose(prices, 1)", "int"),
        ("Ref.choose(prices, 'UK')", "str"),
        ("prices.choose(1)", "int"),
        ("prices.choose('UK')", "str"),
        ("Ref.select(prices, name='UK')", "str"),
    ],
)
def test_choose_overload(source: str, expected: str, catalog: TypeSnapshot) -> None:
    """Select the overload that matches the argument after the receiver."""
    result = analyze_expression(source, environment=catalog)
    assert not result.diagnostics
    assert result.expression_types[0].type == TypeDescriptor("named", name=expected)


def test_reject_receiver_keyword_for_positional_only_parameter(catalog: TypeSnapshot) -> None:
    """The actual receiver convention applies even when its name is self."""
    result = analyze_expression("Ref.select(self=prices, name='UK')", environment=catalog)
    (issue,) = result.diagnostics
    assert issue.code == "LCL152442" and "self" in issue.message


@pytest.mark.parametrize(
    ("source", "expected", "index", "keywords"),
    [
        ("Ref.require(", "Ref", 0, ["self=", "required="]),
        ("Ref.require(prices, ", "TaskState", 1, ["required="]),
        ("prices.require(", "TaskState", 0, ["required="]),
        ("Ref.select(", "Ref", 0, ["name="]),
    ],
)
def test_current_argument(
    source: str, expected: str, index: int, keywords: list[str], catalog: TypeSnapshot
) -> None:
    """Signature help follows the same receiver convention as member completion."""
    syntax = parse_expression_tolerant(source)
    result = analyze_expression(syntax, environment=catalog)
    cursor = syntax.document.span.end
    context = result.get_context_at(cursor)
    assert context and context.expected_type and context.expected_type.name == expected
    help_info = result.get_signature_at(cursor)
    assert help_info and help_info.argument_index == index
    choices = result.get_completions_at(cursor)
    assert [c.insert_text for c in choices if c.kind == "keyword"] == keywords
    member = parse_expression_tolerant(source.split("(")[0][:-1])
    lookup = analyze_expression(member, environment=catalog)
    (choice,) = lookup.get_completions_at(member.document.span.end)
    assert choice.type and choice.type.signatures == help_info.signatures


def test_manual_override_discards_inferred_receiver(catalog: TypeSnapshot) -> None:
    """Replacing the bound signature must also remove the class-access variant."""
    derived = TypeEnvironment(base=catalog)
    method = next(m for m in catalog.declarations["Ref"].members if m.name == "require")
    derived.define_member("Ref", MemberSpec("require", method.type, kind="method"))
    source = "Ref.require(TaskState.SUCCESS)"
    assert not analyze_expression(source, environment=derived.freeze()).diagnostics
    assert analyze_expression(source, environment=catalog).diagnostics


def test_stored_method_keeps_its_calling_convention(catalog: TypeSnapshot) -> None:
    """A class and instance can share a method declaration with different call types."""
    source = (
        "check: Ref.require\n"
        "check_price: prices.require\n"
        "first: check(prices, TaskState.SUCCESS)\n"
        "second: check_price(TaskState.SUCCESS)"
    )
    result = analyze_config(parse_config_tolerant(source), environment=catalog)
    assert not result.diagnostics
    inferred = {symbol.name: symbol.type for symbol in result.symbols}
    assert inferred["first"] == inferred["second"] == catalog.bindings["prices"].type


class Box[T]:
    """Expose a generic result and a method returning the same kind of box."""

    def read(self) -> T:
        raise AssertionError

    def copy(self) -> Self:
        raise AssertionError

    def twice(self, second: T) -> T:
        return second

    def copy_int(self) -> Self:
        raise AssertionError


# Python accepts an explicit specialized receiver even though static checkers
# reject spelling a self annotation alongside a Self result in Python source.
Box[int].copy_int.__annotations__ = {"self": Box[int], "return": Self}


@pytest.fixture(scope="module")
def boxes() -> TypeSnapshot:
    """Make the full generic declaration and concrete instances available together."""
    environment = TypeEnvironment()
    environment.define_class(Box)
    environment.define_variable("Box", TypeDescriptor("class", name="Box"))
    environment.define_variable("box", Box[int])
    environment.define_variable("text_box", Box[str])
    return environment.freeze()


@pytest.mark.parametrize("source", ["box.copy().read()", "Box.read(Box.copy(box))"])
def test_receiver_supplies_generic_arguments(source: str, boxes: TypeSnapshot) -> None:
    """An explicit receiver specializes both Self and the class type parameter."""
    result = analyze_expression(source, environment=boxes)
    assert not result.diagnostics
    assert result.expression_types[0].type == TypeDescriptor("named", name="int")


@pytest.mark.parametrize(
    "source",
    [
        "box.twice('str')",
        "Box.twice(box, 'str')",
        "Box.twice(second='str', self=box)",
        "Box.twice(*(box, 'str'))",
    ],
)
def test_receiver_fixes_parameter_type_before_other_arguments(
    source: str, boxes: TypeSnapshot
) -> None:
    """An incompatible argument must never widen the type fixed by the receiver."""
    result = analyze_expression(source, environment=boxes)
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191"
    assert issue.expected_type == "int" and issue.actual_type == "str"
    assert issue.span and source[issue.span.start.offset : issue.span.end.offset] == "'str'"


def test_explicit_receiver_type_preserves_self(boxes: TypeSnapshot) -> None:
    """A fixed Box[int] receiver still determines the type arguments of Self."""
    good = analyze_expression("Box.copy_int(box)", environment=boxes)
    assert not good.diagnostics
    assert good.expression_types[0].type == boxes.bindings["box"].type
    bad = analyze_expression("Box.copy_int(text_box)", environment=boxes)
    (issue,) = bad.diagnostics
    assert issue.code == "LCL152191" and issue.expected_type == "Box[int]"


@pytest.mark.parametrize(
    "source", ["Box.twice(box, ", "Box.twice(self=box, second=", "Box.twice(second=2, self=box)"]
)
def test_generic_receiver_in_signature_help(source: str, boxes: TypeSnapshot) -> None:
    """Signature help specializes a method even while the call is unfinished."""
    syntax = parse_expression_tolerant(source)
    result = analyze_expression(syntax, environment=boxes)
    cursor = syntax.source.get_position_at(source.index("2") if "2" in source else len(source))
    context = result.get_context_at(cursor)
    integer = TypeDescriptor("named", name="int")
    assert context and context.expected_type == integer
    assert context.signature
    (signature,) = context.signature.signatures
    assert signature.return_type == signature.parameters[1].type == integer


def test_generic_method_without_receiver(boxes: TypeSnapshot) -> None:
    """An argument for the second parameter cannot supply the required receiver."""
    result = analyze_expression("Box.twice(second=3)", environment=boxes)
    (issue,) = result.diagnostics
    assert issue.code == "LCL152271" and "self" in issue.message


def test_method_alias_binds_each_generic_receiver_independently(boxes: TypeSnapshot) -> None:
    """The same alias can accept different boxes without sharing a type argument."""
    source = (
        "call: Box.twice\n"
        "number: call(box, 2)\n"
        "label: call(second='str', self=text_box)\n"
        "bad: call(second='str', self=box)"
    )
    result = analyze_config(parse_config_tolerant(source), environment=boxes)
    inferred = {symbol.name: symbol.type for symbol in result.symbols}
    assert inferred["number"].name == "int" and inferred["label"].name == "str"
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191" and issue.span and issue.span.start.line == 4


class Labels:
    """Accept arbitrary keywords with both receiver conventions."""

    def require(self, state: str, **kw: object) -> str:
        return state

    def choose(self, /, state: str, **kw: object) -> str:
        return state


@pytest.mark.asyncio
async def test_bound_receiver_keyword_cannot_be_supplied_twice() -> None:
    """Extra keywords can reuse the name of a positional-only receiver."""
    environment = TypeEnvironment()
    environment.define_class(Labels)
    environment.define_variable("prices", Labels)
    catalog = environment.freeze()
    invalid = "prices.require('ok', self=prices)"
    valid = "prices.choose('ok', self=prices)"
    module = define_module("labels", {"invalid": invalid, "valid": valid})
    async with define_frame(module, preset={"prices": Labels()}) as frame:
        assert await frame.get("valid") == "ok"
        with pytest.raises(LclEvaluationError) as failure:
            await frame.get("invalid")
        assert isinstance(failure.value.__cause__, TypeError)
    assert not analyze_expression(valid, environment=catalog).diagnostics
    (issue,) = analyze_expression(invalid, environment=catalog).diagnostics
    assert issue.code == "LCL152441" and "self" in issue.message

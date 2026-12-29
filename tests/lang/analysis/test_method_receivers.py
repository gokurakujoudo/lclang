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


@pytest.mark.parametrize("source", ["box.copy().read()", "Box.read(Box.copy(box))"])
def test_receiver_supplies_generic_arguments(source: str) -> None:
    """An explicit receiver specializes both Self and the class type parameter."""
    environment = TypeEnvironment()
    environment.define_class(Box)
    environment.define_variable("Box", TypeDescriptor("class", name="Box"))
    environment.define_variable("box", Box[int])
    result = analyze_expression(source, environment=environment.freeze())
    assert not result.diagnostics
    assert result.expression_types[0].type == TypeDescriptor("named", name="int")

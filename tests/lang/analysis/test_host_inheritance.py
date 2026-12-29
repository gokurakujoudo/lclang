"""Use declared Python inheritance for calls and editor queries."""

import gc
from collections.abc import Callable
from weakref import ref

import pytest

from lclang.lang import parse_expression_tolerant
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
    TypeSnapshot,
)


class Account:
    """Base account shared by two generations of funds."""

    number: int


class Fund(Account):
    """An account accepted by the more specific overload."""


class Listed:
    """An unrelated second base of an index fund."""

    symbol: str


class IndexFund(Fund, Listed):
    """A listed fund inherits both the number and the symbol."""


class Other:
    """Same field as Account without a common account base."""

    number: int


def use(value: Account) -> int:
    """Accept any account."""
    raise AssertionError


def register(value: Listed, price: int) -> str:
    """Require a listed instrument before the price."""
    raise AssertionError


def buy(value: Fund) -> bool:
    """Reject a plain account."""
    raise AssertionError


def make(cls: type[Account]) -> Account:
    """Accept account classes only."""
    raise AssertionError


def transform(operation: Callable[[Fund], Account]) -> Account:
    """Accept a callback whose return type can be more specific."""
    raise AssertionError


def convert(value: Account) -> Fund:
    """Accept a wider input and return a narrower result."""
    raise AssertionError


@pytest.fixture
def accounts() -> TypeSnapshot:
    """Register both bases and subclasses in mixed order."""
    host = TypeEnvironment()
    host.define_class(Account)
    host.define_class(IndexFund)
    host.define_class(Fund)
    host.define_class(Listed)
    host.define_class(Other)
    host.define_variable("account", Account)
    host.define_variable("fund", IndexFund)
    host.define_variable("Fund", type[Fund])
    host.define_variable("other", Other)
    host.define_variable("either", Account | Fund)
    host.define_function("use", use)
    host.define_function("register", register)
    host.define_function("buy", buy)
    host.define_function("make", make)
    host.define_function("transform", transform)
    host.define_function("convert", convert)
    return host.freeze()


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("use(fund)", "int"),
        ("use(either)", "int"),
        ("register(fund, 1)", "str"),
        ("buy(fund)", "bool"),
        ("make(Fund)", "Account"),
        ("transform(convert)", "Account"),
    ],
)
def test_declared_bases_apply_to_host_calls(
    accounts: TypeSnapshot, source: str, expected: str
) -> None:
    """Resolve nominal relationships in direct, union and callback arguments."""
    result = analyze_expression(source, environment=accounts)
    assert not result.diagnostics
    assert result.expression_types[0].type.name == expected


@pytest.mark.parametrize(
    "source", ["buy(account)", "use(other)", "make(fund)", "use(Fund)", "buy(either)"]
)
def test_substitution_is_directional_and_nominal(accounts: TypeSnapshot, source: str) -> None:
    """Reject reverse assignment, a shared member and the wrong receiver kind."""
    result = analyze_expression(source, environment=accounts)
    (issue,) = result.diagnostics
    assert issue.code == "LCL152191"


def test_subclass_argument_keeps_signature_help_and_prefers_exact_overload(
    accounts: TypeSnapshot,
) -> None:
    """Preserve inheritance through a member override and a partial call."""
    host = TypeEnvironment(base=accounts)
    host.define_member("IndexFund", MemberSpec("number", TypeDescriptor("named", name="str")))
    host.define_function(
        "lookup",
        signatures=[
            CallableSignature(
                [ParameterSpec("value", TypeDescriptor("instance", name=owner))],
                TypeDescriptor("named", name=result),
            )
            for owner, result in (("Account", "bool"), ("IndexFund", "str"))
        ],
    )
    updated = host.freeze()
    answer = analyze_expression("lookup(fund)", environment=updated)
    assert not answer.diagnostics and answer.expression_types[0].type.name == "str"
    assert not analyze_expression("use(fund)", environment=updated).diagnostics
    for snapshot, expected in [(accounts, "int"), (updated, "str")]:
        number = analyze_expression("fund.number", environment=snapshot)
        assert number.expression_types[0].type.name == expected
    draft = parse_expression_tolerant("register(fund, ")
    context = analyze_expression(draft, environment=updated).get_context_at(draft.document.span.end)
    assert context and context.expected_type and context.expected_type.name == "int"


def test_shadowing_a_python_declaration_by_name_removes_only_its_evidence(
    accounts: TypeSnapshot,
) -> None:
    """A manual declaration shadows one class without changing the original catalog."""
    host = TypeEnvironment(base=accounts)
    host.define_class("Fund")
    shadow = host.freeze()
    (issue,) = analyze_expression("buy(fund)", environment=shadow).diagnostics
    assert issue.code == "LCL152191"
    assert not analyze_expression("use(fund)", environment=shadow).diagnostics
    assert not analyze_expression("buy(fund)", environment=accounts).diagnostics


def test_an_unregistered_base_with_the_same_name_confers_no_relationship() -> None:
    """A base named Account need not be the class registered under that name."""
    impostor = type("Account", (), {})
    child = type("Portfolio", (impostor,), {})
    host = TypeEnvironment()
    host.define_class(child)
    host.define_class(Account)
    host.define_variable("value", child)
    host.define_function("use", use)
    (issue,) = analyze_expression("use(value)", environment=host.freeze()).diagnostics
    assert issue.code == "LCL152191"


def test_registration_order_and_collection_do_not_change_frozen_evidence() -> None:
    """Register the base in a child environment and release both Python classes."""
    base = type("Asset", (), {})
    stock = type("Stock", (base,), {})
    references = (ref(base), ref(stock))
    host = TypeEnvironment()
    host.define_class(stock)
    host.define_variable("stock", stock)
    host.define_function(
        "price",
        signatures=[
            CallableSignature(
                [ParameterSpec("asset", TypeDescriptor("instance", name="Asset"))],
                TypeDescriptor("named", name="int"),
            )
        ],
    )
    host.define_variable("asset", base)
    before = host.freeze()
    extension = TypeEnvironment(base=before)
    extension.define_class(base)
    after = extension.freeze()
    del base, stock
    gc.collect()
    assert all(reference() is None for reference in references)
    (issue,) = analyze_expression("price(stock)", environment=before).diagnostics
    assert issue.code == "LCL152191"
    assert not analyze_expression("price(stock)", environment=after).diagnostics
    restored = TypeEnvironment()
    for declaration in after.declarations.values():
        restored.define_type(declaration)
    for binding in after.bindings.values():
        restored.define_binding(binding)
    assert not analyze_expression("price(stock)", environment=restored.freeze()).diagnostics

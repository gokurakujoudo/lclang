"""Behavioral contracts for production source policies."""

import ast
import tokenize
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

from scripts import check_errors, check_project
from scripts.check_project import check_source, effective_source_lines


def failures(source: str) -> list[str]:
    """Check an in-memory declaration without creating files."""
    return check_source(source, Path("example.py"))


def test_combined_audit_reads_one_snapshot_and_keeps_rule_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Report policy, registry and error findings in order, then see edits on the next run."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        package = root / "src" / "lclang"
        package.mkdir(parents=True)
        first = package / "a.py"
        last = package / "z.py"
        first.write_text('"""First."""\nLIMIT = 1\nraise ValueError()\n', encoding="utf-8")
        last.write_text('"""Last."""\nassert False\nMODE = 1\n', encoding="utf-8")
        with (
            patch.object(check_project, "ROOT", root),
            patch.object(check_errors, "check_error_registry", return_value=["registry error"]),
            patch.object(Path, "read_text", autospec=True, side_effect=Path.read_text) as read,
            patch.object(ast, "parse", wraps=ast.parse) as parse,
            patch.object(tokenize, "generate_tokens", wraps=tokenize.generate_tokens) as tokens,
        ):
            assert check_project.main() == 1
            assert capsys.readouterr().out.splitlines() == [
                f"{first}:2: constant LIMIT lacks explanation",
                f"{last}:3: constant MODE lacks explanation",
                "registry error",
                f"{first}:3: native proactive failure ValueError must use an LCL error",
                f"{last}:2: ordinary assertions must raise an encoded LCL failure",
            ]
            assert read.call_count == parse.call_count == tokens.call_count == 2

        for path in (first, last):
            path.write_text('"""Clean."""\n', encoding="utf-8")
        with patch.object(check_project, "ROOT", root):
            assert check_project.main() == 0
            assert capsys.readouterr().out == ""

        first.write_text("def broken(\n", encoding="utf-8")
        with (
            patch.object(check_project, "ROOT", root),
            patch.object(check_errors, "check_error_registry") as registry,
            pytest.raises(SyntaxError) as raised,
        ):
            check_project.main()
        assert raised.value.filename == str(first)
        assert raised.value.lineno == 1
        registry.assert_not_called()
        assert capsys.readouterr().out == ""


@pytest.mark.parametrize("count", [199, 200, 201])
def test_code_line_boundary_excludes_documentation_and_comments(count: int) -> None:
    """Only actual implementation lines consume the inclusive budget."""
    source = '"""Example module."""\nimport os\n# Explanation.\n\n' + "value = 1\n" * count
    assert effective_source_lines(source, ast.parse(source)) == count
    assert any("exceeds 200" in item for item in failures(source)) is (count > 200)


def test_multiline_code_imports_and_strings_preserve_physical_count() -> None:
    """Comments disappear without discarding executable text on the same line."""
    source = '''"""Module documentation.
    Not code.
    """
from pathlib import (
    Path,
)
import os; value = 1  # Actual code survives the import.
def calculate(
    value: int,
) -> str:
    """Return text.

    :param value: Input.
    :returns: Text.
    """
    # Local explanation.
    return """first
second
third"""
'''
    assert effective_source_lines(source, ast.parse(source)) == 7


def test_standalone_runtime_text_is_not_mistaken_for_a_docstring() -> None:
    """Only declaration and attribute documentation is excluded from the budget."""
    source = '"""Module."""\npass\n"""ordinary\ntext"""\n'
    assert effective_source_lines(source, ast.parse(source)) == 3


def test_exception_contract_respects_handler_and_nested_scope() -> None:
    """Handled exceptions and nested declarations do not leak into outer docs."""
    source = '''"""Exception example."""
def outer() -> int:
    """Return a recovered value.

    :returns: One.
    """
    def nested() -> None:
        """Fail deliberately.

        :raises ValueError: Always.
        """
        raise ValueError()
    try:
        raise KeyError()
    except LookupError:
        return 1
'''
    assert failures(source) == []
    assert any(
        ":raises ValueError:" in item
        for item in failures(
            '"""Module."""\ndef fail() -> None:\n    """Fail."""\n    raise ValueError()\n'
        )
    )


@pytest.mark.parametrize(
    "name, valid",
    [
        ("__repr__", True),
        ("__del__", True),
        ("__fspath__", True),
        ("__matmul__", True),
        ("_helper__", False),
        ("__class__", False),
    ],
)
def test_only_protocol_methods_receive_dunder_exemption(name: str, valid: bool) -> None:
    """An arbitrary trailing dunder does not bypass semantic naming."""
    source = f'''"""Module."""
class Value:
    """Example value."""
    def {name}(self) -> str:
        """Describe the value.

        :returns: Text.
        """
        return "value"
'''
    assert bool(failures(source)) is not valid


def test_protocol_spelling_does_not_exempt_a_top_level_function() -> None:
    """Only a real class method can implement the repr protocol."""
    assert any(
        "underscore" in item
        for item in failures(
            '"""Module."""\ndef __repr__() -> str:\n'
            '    """Render.\n\n    :returns: Text.\n    """\n    return "value"\n'
        )
    )


def test_named_constants_and_enum_groups_require_explanation() -> None:
    """Constant groups can share a preceding explanation."""
    assert failures('"""Module."""\nLIMIT = 200\n')
    assert failures(
        '"""Module."""\nfrom enum import Enum\n'
        'class Kind(Enum):\n    """Kind."""\n    First = "first"\n'
    )
    assert failures('''"""Module."""
# Measured in code lines; project policy uses 200 to keep modules reviewable.
LIMIT = 200
''') == []
    assert failures('''"""Module."""
from enum import Enum
# Unitless protocol labels; both outcomes are explicit for deterministic routing.
class Outcome(Enum):
    """Protocol outcomes."""
    SUCCESS = "success"
    FAILURE = "failure"
''') == []


@pytest.mark.parametrize(
    "field, problem",
    [
        (":param value:", "empty ':param value:'"),
        (":param value: Input.\n    :param value: Changed.", "duplicate ':param value:'"),
        (":param old: Former input.", "unknown ':param old:'"),
        (":returns: Again.", "duplicate ':returns:'"),
        (":raises ValueError:", "empty ':raises ValueError:'"),
        (
            ":raises ValueError: If input\n        is invalid.",
            "duplicate ':raises ValueError:'",
        ),
        ("Mention :param value: here.", "lacks ':param value:'"),
        (".. code:: text\n\n        :param value: Example.", "lacks ':param value:'"),
    ],
)
def test_field_diagnostic_identifies_declaration_and_marker(field: str, problem: str) -> None:
    """A marker in prose, example code or another field cannot satisfy the contract."""
    source = f'''"""Module."""
def calculate(value: int) -> int:
    """Calculate the value.

    :returns: The result.
    :raises ValueError: If input is invalid.
    {field}
    """
    return value
'''
    assert f"example.py:calculate: docstring {problem}" in failures(source)


def test_indented_descriptions_and_distinct_causes_remain_valid() -> None:
    """Positional, variadic and keyword arguments all accept wrapped descriptions."""
    source = '''"""Module."""
async def calculate(value: int, /, *args: int, limit: int, **extra: int) -> int:
    """Collect inputs.

    :param value:
        First input.
    :param args: Additional inputs.
    :param limit: Upper bound.
    :param extra: Named inputs.
    :returns:
        The total.
    :raises ValueError: If the limit is negative.
    :raises ValueError: If the total exceeds the limit.
    """
    return value
'''
    assert failures(source) == []
    assert failures(source.replace("        The total.", "")) == [
        "example.py:calculate: docstring empty ':returns:'"
    ]


def test_dataclass_fields_distinguish_arguments_from_computed_attributes() -> None:
    """Computed attributes cannot be passed to the generated constructor."""
    source = '''"""Module."""
from dataclasses import dataclass, field

@dataclass
class Value:
    """Calculate the total.

    :param amount: Original value.
    :ivar total: Value after tax.
    """

    amount: int
    total: int = field(init=False)
'''
    assert failures(source) == []
    assert failures(source.replace(":ivar total:", ":param total:")) == [
        "example.py:Value: docstring unknown ':param total:'",
        "example.py:Value: docstring lacks ':ivar total:'",
    ]
    assert failures(source.replace("Value after tax.", "")) == [
        "example.py:Value: docstring empty ':ivar total:'"
    ]


def test_constructor_and_inherited_arguments_do_not_require_local_annotations() -> None:
    """Check explicit constructor inputs and leave inherited names to their defining class."""
    source = '''"""Module."""
class Parent:
    """Construct a parent.

    :param name: Display name.
    """

    def __init__(self, name: str) -> None:
        """Save the display name.

        :param name: Display name.
        """
        self.name = name

class Child(Parent):
    """Reuse the parent's initialization.

    :param name: Display name.
    """
'''
    assert failures(source) == []
    assert failures(source.replace(":param name:", ":param old:", 1)) == [
        "example.py:Parent: docstring unknown ':param old:'"
    ]


def test_receiver_names_only_have_special_meaning_in_receiver_position() -> None:
    """Regular inputs named self or cls still need documentation."""
    source = '''"""Module."""
def describe(self: str) -> None:
    """Describe a string.

    :param self: String to describe.
    """

class Value:
    """Convert a value."""

    def convert(self, cls: type) -> None:
        """Choose a target type.

        :param cls: Target class.
        """

    @staticmethod
    def accept(cls: type) -> None:
        """Register a type.

        :param cls: Type to accept.
        """
'''
    assert failures(source) == []
    assert failures(source.replace("    :param self: String to describe.", "")) == [
        "example.py:describe: docstring lacks ':param self:'"
    ]

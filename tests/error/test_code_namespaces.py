"""Public vocabulary names and cold package import contracts."""

import re
from pathlib import Path

import pytest

import lclang
import lclang.error as errors
from lclang.error.codes.code_registry import CODE_ENUMS
from tests.support.process_execution import run_source_python


def test_code_vocabularies_have_descriptive_public_names_and_order() -> None:
    """Each domain exports one sorted enum with Exx reason identifiers."""
    for domain, group in enumerate(CODE_ENUMS):
        assert getattr(errors, group.__name__) is group
        assert group.__name__ in errors.__all__
        assert group.__module__.split(".")[-1].startswith(f"e{domain}_")
        assert list(map(str, group)) == sorted(map(str, group))
        assert all(
            re.fullmatch(r"E" + str(member)[4:6] + r"_[A-Z][A-Z0-9_]*", member.name)
            for member in group
        )
    assert not hasattr(errors, "Code")


@pytest.mark.parametrize(
    "first",
    [
        "error",
        "lang",
        "lang.common",
        "lang.ast",
        "lang.engine",
        "lang.runtime",
        "lang.stdlib",
        "lang.types",
        "config",
        "cli",
        "workflow",
        "logger",
        "utils",
    ],
)
def test_major_packages_import_without_prior_initialization(first: str) -> None:
    """A fresh interpreter can enter through each supported package."""
    probe = ""
    if first == "cli":
        probe = (
            "import asyncio, sys\n"
            "from lclang.cli.builtin_command import LCLANG_CLI_ENTRANCE\n"
            "assert asyncio.run(LCLANG_CLI_ENTRANCE.run(['python', 'tool.py', '-v'])) == 0\n"
            "assert 'lclang.cli.command_execution' not in sys.modules\n"
            "assert 'lclang.config' not in sys.modules\n"
        )
    elif first == "logger":
        probe = (
            "from typing import get_type_hints\n"
            "from lclang.logger import resolve_logger_config\n"
            "hints = get_type_hints(resolve_logger_config)\n"
            "from lclang.lang.runtime import Frame\n"
            "assert hints['frame'] is Frame\n"
        )
    source = (
        f"import lclang.{first}\n"
        f"{probe}"
        "from lclang.lang import define_module, parse_expression\n"
        "from lclang.error import LanguageErrorCode\n"
        "assert define_module('cold', {}).name == 'cold'\n"
        "assert parse_expression('1') is not None\n"
        "assert str(LanguageErrorCode.E31_DIVISION_BY_ZERO) == 'LCL131421'\n"
    )
    result = run_source_python(["-c", source])
    assert result.returncode == 0, result.stdout + result.stderr


def test_root_contains_metadata_and_functional_packages_only() -> None:
    """Daily APIs and old forwarding modules do not leak through the root."""
    root = Path(__file__).resolve().parents[2] / "src/lclang"
    assert sorted(path.name for path in root.glob("*.py")) == ["__init__.py", "__version__.py"]
    assert lclang.__all__ == []
    assert not hasattr(lclang, "LclError")
    assert not hasattr(lclang, "define_frame")
    assert not hasattr(lclang, "parse_expression")

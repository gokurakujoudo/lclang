"""Behavioural tests for the executable lclang CLI module entrance."""

import asyncio
import runpy
import shlex
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from lclang.__version__ import __version__
from lclang.cli.builtin_command import LCLANG_CLI_ENTRANCE
from lclang.cli.builtin_documentation import render_builtin_docs
from tests.support.process_execution import run_source_python

# Full argv prefix used by in-process module entrance cases.
MODULE_ARGV = ("python", "__main__.py")

# Valid fixed-point combinator used by the screenshot-shaped regression.
Z_OVERRIDE = "LCL[(f) -> ((x) -> f((*args) -> x(x)(*args)))" "((x) -> f((*args) -> x(x)(*args)))]"
# Deliberately incomplete quicksort marker: the final Z-call parenthesis is absent.
MALFORMED_QUICKSORT_OVERRIDE = (
    "LCL[Z((again) -> (items) -> [] if not items else "
    "[*again([item for item in items[1:] if item < items[0]]), items[0], "
    "*again([item for item in items[1:] if item >= items[0]])]]"
)


def test_parse_lcl_renders_a_non_evaluating_static_result_tree(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Static inspection preserves ordered literal leaves and unsafe expressions."""
    literal_status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "parse_lcl", "-o", "RESULT", "100"])
    )
    assert literal_status == 0
    assert capsys.readouterr().out == ("RESULT: (str) '100' (external)\n")

    malformed_status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "parse_lcl", "-o", "RESULT", "LCL[bad +]"])
    )
    assert malformed_status == 0
    assert capsys.readouterr().out == ("RESULT: (str) 'LCL[bad +]' (external)\n")

    lazy_constant_status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "parse_lcl", "-o", "RESULT", "LCL['100']"])
    )
    assert lazy_constant_status == 0
    assert "RESULT: '100' (" in capsys.readouterr().out

    status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run(
            [
                *MODULE_ARGV,
                "parse_lcl",
                "-o",
                "a",
                "100",
                "-o",
                "b",
                "200",
                "-o",
                "RESULT",
                "LCL[a+b]",
            ]
        )
    )
    assert status == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("RESULT: a + b (") and "not evaluated" in lines[0]
    assert lines[1] == "├─ a: (str) '100' (external)"
    assert lines[2] == "└─ b: (str) '200' (external)"

    unsafe_status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "parse_lcl", "-o", "RESULT", "LCL[1 / 0 + missing]"])
    )
    assert unsafe_status == 0
    unsafe_output = capsys.readouterr().out
    assert "1 / 0 + missing (" in unsafe_output and "not evaluated" in unsafe_output
    assert "missing:" in unsafe_output
    assert "LclNameError" in unsafe_output

    native_status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run(
            [
                *MODULE_ARGV,
                "parse_lcl",
                "-o",
                "a",
                "items",
                "-o",
                "RESULT",
                "LCL[len(a) + iter.first([a])]",
            ]
        )
    )
    assert native_status == 0
    native_output = capsys.readouterr().out
    assert "len:" in native_output and "(native)" in native_output
    assert "iter:" in native_output
    assert "Builtin Function: len" in native_output
    assert "Builtin Namespace: iter" in native_output
    assert "a: (str) 'items' (external)" in native_output
    assert "mappingproxy" not in native_output
    assert "0x" not in native_output


def test_builtins_command_prints_the_reviewed_inventory(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command returns the complete renderer output without parameters."""
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "builtins"])) == 0
    captured = capsys.readouterr()
    assert captured.out == f"{render_builtin_docs()}\n"
    assert captured.err == ""
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "builtins", "-h"])) == 0
    help_output = capsys.readouterr().out
    assert "List canonical LCL builtins" in help_output


def test_eval_lcl_returns_string_values_and_maps_usage_and_evaluation_errors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Literal overrides concatenate while missing and failing results use status two."""
    status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run(
            [
                *MODULE_ARGV,
                "eval_lcl",
                "-o",
                "a",
                "100",
                "-o",
                "b",
                "200",
                "-o",
                "RESULT",
                "LCL[a+b]",
            ]
        )
    )
    assert status == 0
    assert capsys.readouterr().out == "100200\n"

    assert asyncio.run(LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "eval_lcl"])) == 2
    assert "missing required parameter: RESULT" in capsys.readouterr().err
    assert (
        asyncio.run(
            LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "eval_lcl", "-o", "RESULT", "LCL[1 / 0]"])
        )
        == 2
    )
    assert "division by zero" in capsys.readouterr().err


def test_force_strictly_parses_only_marked_result_overrides(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exact valueless FORCE reports marked RESULT syntax with a source underline."""
    valid = [
        *MODULE_ARGV,
        "eval_lcl",
        "-o",
        "RESULT",
        "LCL[1 + 2]",
        "-o",
        "FORCE",
    ]
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(valid)) == 0
    assert capsys.readouterr().out == "3\n"

    literal = [*valid]
    literal[5] = "1 + 2"
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(literal)) == 0
    assert capsys.readouterr().out == "1 + 2\n"

    malformed = [*valid]
    malformed[5] = "LCL[1 +]"
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(malformed)) == 2
    error = capsys.readouterr().err
    assert "[LCL121491:" in error
    assert "RESULT=LCL[1 +]" in error
    assert "^" in error

    empty = [*valid]
    empty[5] = "LCL[]"
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(empty)) == 2
    assert "RESULT=LCL[]" in capsys.readouterr().err

    assigned_force = [*malformed, "false"]
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(assigned_force)) == 0
    assert capsys.readouterr().out == "LCL[1 +]\n"

    valueless_result = [*MODULE_ARGV, "eval_lcl", "-o", "RESULT", "-o", "FORCE"]
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(valueless_result)) == 0
    assert capsys.readouterr().out == "True\n"


def test_force_redacts_masked_result_and_ignores_other_markers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Strict diagnostics hide masked RESULT text and remain RESULT-scoped."""
    masked_value = "LCL[secret +]"
    masked = [
        *MODULE_ARGV,
        "eval_lcl",
        "-o",
        "RESULT!",
        masked_value,
        "-o",
        "FORCE",
    ]
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(masked)) == 2
    error = capsys.readouterr().err
    assert "RESULT=*masked*" in error
    assert "secret" not in error

    other = [
        *MODULE_ARGV,
        "eval_lcl",
        "-o",
        "broken",
        "LCL[1 +]",
        "-o",
        "RESULT",
        "LCL[broken]",
        "-o",
        "FORCE",
    ]
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(other)) == 0
    assert capsys.readouterr().out == "LCL[1 +]\n"


def test_parse_lcl_eval_flag_renders_success_and_failure_cache_trees(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Valueless EVAL opts into cached inspection without losing failed trees."""
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "parse_lcl", "-h"])) == 0
    eval_help = capsys.readouterr().out
    assert "EVAL" in eval_help
    assert "FORCE" in eval_help
    assert "default=False" in eval_help

    success_status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run(
            [
                *MODULE_ARGV,
                "parse_lcl",
                "-o",
                "base",
                "LCL[1 + 1]",
                "-o",
                "RESULT",
                "LCL[base + 1]",
                "-o",
                "EVAL",
            ]
        )
    )
    assert success_status == 0
    success_lines = capsys.readouterr().out.splitlines()
    assert success_lines[0].startswith("RESULT: base + 1 (")
    assert success_lines[1].startswith("└─ base: 1 + 1 (")
    assert success_lines[-1] == "Result: (int) 3"

    failure_status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run(
            [
                *MODULE_ARGV,
                "parse_lcl",
                "-o",
                "EVAL",
                "-o",
                "RESULT",
                "LCL[1 / 0]",
            ]
        )
    )
    assert failure_status == 0
    failure_output = capsys.readouterr().out
    assert "RESULT: 1 / 0 (" in failure_output
    assert "division by zero" in failure_output
    assert "Error in evaluating RESULT [LCL131421:" in failure_output

    eval_status = asyncio.run(
        LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "eval_lcl", "-o", "RESULT", "100", "-o", "EVAL"])
    )
    assert eval_status == 0
    assert capsys.readouterr().out == "100\n"


def test_eval_lcl_reports_malformed_override_and_lexical_variable_stacks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Malformed screenshot input and valid closure failures identify their owners."""
    malformed_args = [
        *MODULE_ARGV,
        "eval_lcl",
        "-o",
        "Z",
        Z_OVERRIDE,
        "-o",
        "quicksort",
        MALFORMED_QUICKSORT_OVERRIDE,
        "-o",
        "RESULT",
        "LCL[quicksort([7, 2, 9, 2, -1, 5])]",
    ]
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(malformed_args)) == 2
    malformed_error = capsys.readouterr().err
    assert "TypeError: 'str' object is not callable" in malformed_error
    assert "Error in evaluating RESULT [LCL132811:" in malformed_error

    parse_args = [*malformed_args]
    parse_args[2] = "parse_lcl"
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(parse_args)) == 0
    parse_output = capsys.readouterr().out
    assert "quicksort: (str)" in parse_output and "(external)" in parse_output

    valid_failure_args = [
        *MODULE_ARGV,
        "eval_lcl",
        "-o",
        "quicksort",
        "LCL[(items) -> 1 / 0]",
        "-o",
        "RESULT",
        "LCL[quicksort([1])]",
    ]
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run(valid_failure_args)) == 2
    valid_error = capsys.readouterr().err
    assert "division by zero" in valid_error
    assert valid_error.index("RESULT: quicksort(") < valid_error.index("quicksort: 1 / 0 (")


def test_module_help_version_and_real_subprocess_are_deterministic(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The installed-style module owns built-ins and runs opaque Unicode tokens."""
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "-h"])) == 0
    help_output = capsys.readouterr().out
    assert "parse_lcl" in help_output
    assert "eval_lcl" in help_output
    assert "builtins" in help_output
    assert asyncio.run(LCLANG_CLI_ENTRANCE.run([*MODULE_ARGV, "-v"])) == 0
    assert capsys.readouterr().out == f"__main__.py {__version__}\n"

    monkeypatch.setattr(
        sys,
        "argv",
        ["__main__.py", "eval_lcl", "-o", "RESULT", "ambient"],
    )
    with pytest.raises(SystemExit) as stopped:
        runpy.run_module("lclang.cli.__main__", run_name="__main__")
    assert stopped.value.code == 0
    assert capsys.readouterr().out == "ambient\n"
    imported = runpy.run_module("lclang.cli.__main__", run_name="lclang_cli_probe")
    assert imported["LCLANG_CLI_ENTRANCE"] is LCLANG_CLI_ENTRANCE
    assert capsys.readouterr().out == ""

    with TemporaryDirectory() as directory:
        root = Path(directory)
        completed = run_source_python(
            [
                "-m",
                "lclang.cli",
                "eval_lcl",
                "-o",
                "left",
                "值",
                "-o",
                "right",
                "--literal",
                "-o",
                "RESULT",
                "LCL[left + right]",
            ],
            cwd=root,
        )
        assert completed.returncode == 0
        assert completed.stdout == "值--literal\n"
        assert completed.stderr == ""
        assert list(root.iterdir()) == []

        builtin_process = run_source_python(["-m", "lclang.cli", "builtins"], cwd=root)
        assert builtin_process.returncode == 0
        assert builtin_process.stdout == f"{render_builtin_docs()}\n"
        assert builtin_process.stderr == ""
        assert list(root.iterdir()) == []


@pytest.mark.parametrize(
    ("arguments", "usage", "status"),
    [
        (["--help"], "<command>", 0),
        (["eval_lcl", "-h"], "eval_lcl", 0),
        (["missing"], "<command>", 2),
        (["eval_lcl", "--bad-option"], "<command>", 2),
        (["--version"], "", 0),
    ],
)
def test_module_usage(
    arguments: list[str],
    usage: str,
    status: int,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Module help and usage errors name the invocation, keeping version compatibility."""
    monkeypatch.setattr(sys, "argv", ["__main__.py", *arguments])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_module("lclang.cli.__main__", run_name="__main__")
    assert stopped.value.code == status
    out, err = capsys.readouterr()
    if not usage:
        assert (out, err) == (f"__main__.py {__version__}\n", "")
    else:
        assert f"Usage: python -m lclang.cli {usage}" in (err if status else out)
        assert not (out if status else err)
        if arguments == ["--help"]:
            assert out.endswith('  python -m lclang.cli eval_lcl -o RESULT "LCL[6 * 7]"\n')


def test_embedded_label(capsys: pytest.CaptureFixture[str]) -> None:
    """Embedding the builtins in a script retains its actual filename."""
    for name in ("orders.py", "__main__.py"):
        assert asyncio.run(LCLANG_CLI_ENTRANCE.run(["python", name, "-h"])) == 0
        assert capsys.readouterr().out.startswith(f"Usage: {name} <command>")


def test_copy_and_run_the_example_from_module_help() -> None:
    """The example printed by the actual module executes with its displayed arguments."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        help_process = run_source_python(["-m", "lclang.cli", "--help"], cwd=root)
        assert help_process.returncode == 0 and not help_process.stderr
        example = help_process.stdout.split("Example:\n", 1)[1].strip()
        executable, *arguments = shlex.split(example)
        assert executable == "python"
        result = run_source_python(arguments, cwd=root)
        assert (result.returncode, result.stdout, result.stderr) == (0, "42\n", "")
        invalid = run_source_python(["-m", "lclang.cli", "unknown"], cwd=root)
        assert invalid.returncode == 2 and not invalid.stdout
        assert "Usage: python -m lclang.cli <command>" in invalid.stderr
        assert list(root.iterdir()) == []

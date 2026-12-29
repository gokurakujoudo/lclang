"""Exercise the module's non-executing check and the established runtime commands."""

import runpy
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from lclang.cli import builtin_command
from lclang.cli.static_check import report_issues
from lclang.error import AnalysisDiagnostic, LanguageErrorCode
from tests.support.process_execution import run_source_python

MASKED = 'secret!: "private-value" + 1\nnext!: "more-private" +'
PENDING = 'using f"{__dir__}/{probe()}.lclcfg"\nlogger.console.level: probe()'
USING = 'using f"{__dir__}/child.lclcfg"\nvalue: 1'
INVALID_CHILD = "broken: 1 +"


def run_module(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    """Run the package adapter with its normal argv layout in this process."""
    monkeypatch.setattr(sys, "argv", ["__main__.py", *args])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_module("lclang.cli.__main__", run_name="__main__")
    assert type(stopped.value.code) is int
    return stopped.value.code


@pytest.mark.parametrize(
    ("expression", "status", "diagnostic"),
    [
        ("40 + 2", 0, ""),
        ("-1", 0, ""),
        ("1 / 0", 0, ""),
        ("1 +", 1, "expression:1:4: error LCL121491: expected an expression atom\n"),
        ('abs("secret")', 1, "expression:1:5: error LCL152192: no matching overload\n"),
        (
            "callback(3)",
            0,
            "expression:1:1: warning LCL151311: unknown symbol (the host may supply it)\n",
        ),
    ],
)
def test_check_expression_status_and_streams(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    expression: str,
    status: int,
    diagnostic: str,
) -> None:
    """Only proven static problems fail a check, and source values stay private."""
    assert run_module(monkeypatch, "check_lcl", "--expression", expression) == status
    assert capsys.readouterr() == ("", diagnostic)


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--expression",),
        ("--expression", "--verbose"),
        ("--expression", "-o"),
        ("--verbose", "--expression", "private"),
        ("--expression", "private", "--verbose"),
        ("--config", "private.txt"),
        ("--expression", "private", "--config", "private.lclcfg"),
        ("--help", "private"),
        ("-o", "private"),
    ],
)
def test_check_rejects_runtime_options_without_echoing_operands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], args: tuple[str, ...]
) -> None:
    """Reject a misplaced option instead of consuming it as a source value."""
    assert run_module(monkeypatch, "check_lcl", *args) == 2
    out, err = capsys.readouterr()
    assert not out and "Usage: python -m lclang.cli check_lcl" in err
    assert "private" not in err


def test_check_help_distinguishes_literal_strict_and_tree_modes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Expose the module command at the root and explain its scope on stdout."""
    assert run_module(monkeypatch, "--help") == 0
    assert "check_lcl" in capsys.readouterr().out
    assert run_module(monkeypatch, "check_lcl", "--help") == 0
    out, err = capsys.readouterr()
    assert not err
    for detail in ("--expression", "--config", "literal", "LCL[", "FORCE", "EVAL", "--verbose"):
        assert detail in out


def test_check_stops_before_frames_callbacks_loggers_and_imports(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Use the same host callback in a runtime control and both static inputs."""
    invocations: list[str] = []

    def probe() -> str:
        invocations.append("called")
        return "DEBUG"

    entrance = replace(builtin_command.LCLANG_CLI_ENTRANCE, lcl_mixin={"probe": probe})
    monkeypatch.setattr(builtin_command, "LCLANG_CLI_ENTRANCE", entrance)
    assert run_module(monkeypatch, "eval_lcl", "-o", "RESULT", "LCL[probe()]") == 0
    assert capsys.readouterr().out == "DEBUG\n" and invocations == ["called"]
    invocations.clear()
    assert run_module(monkeypatch, "check_lcl", "--expression", "probe()") == 0
    assert "LCL151311" in capsys.readouterr().err
    with TemporaryDirectory() as directory:
        root = Path(directory)
        path = root / "jobs.lclcfg"
        path.write_text(PENDING, encoding="utf-8-sig")
        assert run_module(monkeypatch, "check_lcl", "--config", str(path)) == 0
        out, err = capsys.readouterr()
        assert not out and "LCL342381" in err and "probe" not in err
        assert list(root.iterdir()) == [path]
    assert not invocations


def test_check_sanitizes_multiple_config_errors_and_unreadable_files(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Preserve source order and codes without exposing masked text or file names."""
    with TemporaryDirectory() as directory:
        path = Path(directory, "private.lclcfg")
        args = ("check_lcl", "--config", str(path))
        assert run_module(monkeypatch, *args) == 2
        assert capsys.readouterr() == ("", "config: error LCL321711: cannot read input\n")
        path.write_bytes(b"\xff")
        assert run_module(monkeypatch, *args) == 2
        assert capsys.readouterr() == ("", "config: error LCL321721: cannot read input\n")
        path.write_text(MASKED, encoding="utf-8")
        assert run_module(monkeypatch, *args) == 1
        out, err = capsys.readouterr()
        assert not out and "private" not in err and "secret" not in err
        first, second = err.splitlines()
        assert first.startswith("config:1:") and "error LCL153191" in first
        assert second.startswith("config:2:") and "error LCL121491" in second


def test_static_using_leaves_a_real_neighbor_unread(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the requested file contributes errors, even if a target exists."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        path = root / "main.lclcfg"
        path.write_text(USING, encoding="utf-8")
        (root / "child.lclcfg").write_text(INVALID_CHILD, encoding="utf-8")
        assert run_module(monkeypatch, "check_lcl", "--config", str(path)) == 0
        out, err = capsys.readouterr()
        assert not out and "LCL342381" in err and "LCL121491" not in err
        assert "child.lclcfg" not in err


def test_locationless_issue_preserves_severity_without_exposing_its_message(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Print a registry description even when no source location is available."""
    issues = (
        AnalysisDiagnostic(LanguageErrorCode.E52_NOT_CALLABLE, "error", "private input", None),
        AnalysisDiagnostic(LanguageErrorCode.E51_UNKNOWN_SYMBOL, "error", "private name", None),
    )
    assert report_issues("expression", issues) == 1
    out, err = capsys.readouterr()
    assert not out and "private" not in err
    assert err.splitlines() == [
        "expression: error LCL152161: not callable",
        "expression: warning LCL151311: unknown symbol (the host may supply it)",
    ]


def test_real_module_keeps_static_and_runtime_exit_codes_distinct() -> None:
    """Check the actual process streams, status and legacy override positions."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "jobs.lclcfg"
        source.write_text(MASKED, encoding="utf-8")

        def invoke(*args: str) -> subprocess.CompletedProcess[str]:
            return run_source_python(["-m", "lclang.cli", *args], cwd=root)

        good = invoke("check_lcl", "--expression", "1 / 0")
        assert (good.returncode, good.stdout, good.stderr) == (0, "", "")
        bad = invoke("check_lcl", "--config", source.name)
        assert bad.returncode == 1 and not bad.stdout
        assert "LCL153191" in bad.stderr and "private" not in bad.stderr
        usage = invoke("check_lcl", "--expression", "1 +", "--verbose")
        assert usage.returncode == 2 and not usage.stdout and "Usage:" in usage.stderr

        overrides = ("-o", "RESULT", "LCL[1 +]", "-o", "FORCE")
        literal = invoke("eval_lcl", *overrides, "--verbose")
        assert (literal.returncode, literal.stdout, literal.stderr) == (0, "LCL[1 +]\n", "")
        forced = invoke("eval_lcl", "--verbose", *overrides)
        assert forced.returncode == 2 and not forced.stdout
        assert "forced RESULT parse failed" in forced.stderr
        tree = invoke("parse_lcl", "-o", "RESULT", "LCL[1 / 0]", "-o", "EVAL")
        assert tree.returncode == 0 and "division by zero" in tree.stdout
        assert list(root.iterdir()) == [source]

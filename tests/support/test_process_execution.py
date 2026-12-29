"""Run source tests from an unrelated directory with a conflicting import path."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from tests.support.process_execution import run_source_python


@pytest.mark.parametrize("flags", [(), ("-S",)], ids=["normal", "without-site"])
def test_python_uses_this_checkout_from_another_directory(
    flags: tuple[str, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The parent directory and its PYTHONPATH cannot select a different revision."""
    repository = Path(__file__).resolve().parents[2]
    source = (
        "import os, sys, lclang\n"
        "print(os.getcwd(), sys.executable, lclang.__file__, sep='\\n')\n"
        "print(os.environ['PYTHONPATH'])\n"
    )
    with TemporaryDirectory(prefix="outside checkout ") as outside, monkeypatch.context() as local:
        (Path(outside) / "lclang.py").write_text("raise AssertionError\n", encoding="utf-8")
        local.chdir(outside)
        local.setenv("PYTHONPATH", outside)
        result = run_source_python([*flags, "-c", source])
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == [
            str(repository),
            sys.executable,
            str(repository / "src/lclang/__init__.py"),
            str(repository / "src"),
        ]
        assert result.stderr == ""
        assert os.environ["PYTHONPATH"] == outside


def test_process_honors_explicit_encoding_and_environment() -> None:
    """A legacy code page applies to both streams without reinterpreting arguments."""
    with TemporaryDirectory(prefix="working directory ") as directory:
        source = (
            "import os, sys\n"
            "assert os.path.samefile(os.getcwd(), sys.argv[2])\n"
            "print(os.environ['LABEL'], sys.argv[1])\n"
            "print('coût €', file=sys.stderr)\n"
            "raise SystemExit(7)\n"
        )
        env = {**os.environ, "LABEL": "café", "PYTHONIOENCODING": "utf-8"}
        result = run_source_python(
            ["-c", source, '"two words"', directory], cwd=directory, env=env, encoding="cp1252"
        )
        assert result.returncode == 7
        assert result.stdout == 'café "two words"\n'
        assert result.stderr == "coût €\n"
        assert env["PYTHONIOENCODING"] == "utf-8"


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_invalid_output_fails_strict_decoding(stream: str) -> None:
    """Even on Windows a reader thread cannot hide a decoding failure."""
    with pytest.raises(UnicodeDecodeError):
        run_source_python(["-c", f"import sys\nsys.{stream}.buffer.write(b'\\xff')"])


def test_process_timeout_reaches_the_caller() -> None:
    """An unresponsive guest cannot hold the test suite open."""
    with pytest.raises(subprocess.TimeoutExpired):
        run_source_python(["-c", "import threading\nthreading.Event().wait(3)"], timeout=0.1)

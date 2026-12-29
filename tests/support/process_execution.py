"""Run Python against the checkout that owns these tests."""

import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]


def build_source_environment(
    *,
    env: Mapping[str, str] | None = None,
    encoding: str = "utf-8",
    extra_paths: Sequence[Path] = (),
) -> dict[str, str]:
    """Replace ambient import paths and set the encoding of the child's pipes."""
    paths = (REPOSITORY / "src", *extra_paths)
    environment = dict(os.environ if env is None else env)
    environment["PYTHONPATH"] = os.pathsep.join(map(str, paths))
    environment["PYTHONIOENCODING"] = encoding
    return environment


def run_source_python(
    args: Sequence[str],
    *,
    cwd: Path | str = REPOSITORY,
    env: Mapping[str, str] | None = None,
    encoding: str = "utf-8",
    timeout: float = 30,
) -> subprocess.CompletedProcess[str]:
    """Capture both streams and preserve exit status for the caller's assertions."""
    result = subprocess.run(
        [sys.executable, *args],
        cwd=cwd,
        env=build_source_environment(env=env, encoding=encoding),
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    # Decode on the calling thread on Windows. Universal newlines would erase lone CRs.
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        result.stdout.decode(encoding).replace(os.linesep, "\n"),
        result.stderr.decode(encoding).replace(os.linesep, "\n"),
    )

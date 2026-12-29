"""Run the authoritative lclang quality gate."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# GitHub represents a missing tip on ref creation or deletion with an all-zero object ID.
ZERO_SHA = "0" * 40
Command = tuple[str, ...]


def find_new_ref_base(default: str, ref: str, head: str, cwd: Path) -> str:
    """Find where a new ref forked, or use Git's empty tree for unrelated history."""
    if ref != f"refs/heads/{default}":
        result = subprocess.run(
            ("git", "merge-base", f"refs/remotes/origin/{default}", head),
            cwd=cwd,
            stdout=subprocess.PIPE,
            encoding="ascii",
            check=False,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        if result.returncode != 1:  # Only status 1 means the histories have no common ancestor.
            result.check_returncode()
    empty_tree = subprocess.check_output(
        ("git", "hash-object", "-t", "tree", "--stdin"), cwd=cwd, input="", encoding="ascii"
    )
    return empty_tree.strip()


def select_committed_range(environment: Mapping[str, str], cwd: Path) -> str | None:
    """Select the GitHub event's committed diff independently of the checked-out merge ref."""
    event = environment.get("GITHUB_EVENT_NAME")
    if event not in {"push", "pull_request"}:
        return None
    base = environment["LCLANG_DIFF_BASE"]
    head = environment["LCLANG_DIFF_HEAD"]
    if not base or not head:
        raise ValueError(f"Missing Git revisions for the {event} event")
    if event == "pull_request":
        return f"{base}...{head}"
    if head == ZERO_SHA:
        return None
    if base == ZERO_SHA:
        base = find_new_ref_base(
            environment["LCLANG_DEFAULT_BRANCH"], environment["GITHUB_REF"], head, cwd
        )
    return f"{base}..{head}"


def quality_commands(python: Path, revisions: str | None = None) -> tuple[Command, ...]:
    """Return quality commands in their fail-fast order.

    :param python: Python interpreter used for module-based tools.
    :param revisions: Additional committed range from the CI event, if any.
    :returns: Immutable command sequence.
    """
    executable = str(python)
    whitespace: list[Command] = [
        ("git", "diff", "--check"),
        ("git", "diff", "--cached", "--check"),
    ]
    if revisions is not None:
        whitespace.append(("git", "diff", "--check", revisions, "--"))
    return (
        *whitespace,
        (executable, "-m", "black", "--check", "src", "scripts", "tests"),
        (executable, "-m", "ruff", "check", "."),
        (executable, "-m", "scripts.check_project"),
        (executable, "-m", "scripts.security_audit"),
        (executable, "-m", "mypy"),
        (executable, "-m", "pyright", "--pythonpath", executable),
        (
            executable,
            "-m",
            "pytest",
            "-m",
            "docs",
            "--no-cov",
            "--junitxml=reports/tests-docs.xml",
        ),
        (
            executable,
            "-m",
            "pytest",
            "-m",
            "not docs",
            "--junitxml=reports/tests-behavior.xml",
            "--cov-report=xml:reports/coverage.xml",
            "--cov-report=json:reports/coverage.json",
            "--cov-report=html:reports/htmlcov",
        ),
    )


def run_commands(commands: tuple[Command, ...], cwd: Path = ROOT) -> int:
    """Run commands until one fails.

    :param commands: Commands to execute.
    :param cwd: Working directory shared by every command.
    :returns: Zero on success or the first failing return code.
    """
    for command in commands:
        result = subprocess.run(command, cwd=cwd, check=False)
        if result.returncode:
            return result.returncode
    return 0


def main() -> int:
    """Run the complete quality gate with the active interpreter.

    :returns: Zero only when every checker succeeds.
    """
    revisions = select_committed_range(os.environ, ROOT)
    return run_commands(quality_commands(Path(sys.executable), revisions))


if __name__ == "__main__":
    sys.exit(main())

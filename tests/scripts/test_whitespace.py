"""Exercise the quality gate's whitespace checks against actual Git histories."""

import os
import subprocess
from collections.abc import Iterator
from itertools import takewhile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

from scripts import quality

ZERO = "0" * 40


def git(root: Path, *arguments: str) -> str:
    """Run local Git in the fixture only, independent of the contributor's identity."""
    return subprocess.run(
        (
            "git",
            "-c",
            "user.email=tests@example.org",
            "-c",
            "user.name=Tests",
            "-c",
            "commit.gpgSign=false",
            "-c",
            "core.autocrlf=false",
            *arguments,
        ),
        cwd=root,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=True,
    ).stdout.strip()


@pytest.fixture
def repository(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Start with one tracked file and an unrelated historical whitespace defect."""
    # A caller running tests from a Git hook may already have an index and worktree selected.
    for name in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
    ):
        monkeypatch.delenv(name, raising=False)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        git(root, "init", "-q", "--initial-branch=main")
        (root / "history.txt").write_bytes(b"old defect \n")
        (root / "sample.txt").write_bytes(b"first\nsecond\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "Base")
        yield root


def check_whitespace(
    root: Path,
    capture: pytest.CaptureFixture[str],
    event: str = "",
    base: str = "",
    head: str = "",
    ref: str = "refs/heads/topic",
) -> tuple[int, str]:
    """Run only the real Git prefix of the gate with the supplied CI event."""
    environment = {
        "GITHUB_EVENT_NAME": event,
        "GITHUB_REF": ref,
        "LCLANG_DIFF_BASE": base,
        "LCLANG_DIFF_HEAD": head,
        "LCLANG_DEFAULT_BRANCH": "main",
    }
    run_commands = quality.run_commands

    def run_git(commands: tuple[quality.Command, ...]) -> int:
        prefix = tuple(takewhile(lambda command: command[0] == "git", commands))
        return run_commands(prefix, cwd=root)

    with (
        patch.object(os, "environ", dict(os.environ) | environment),
        patch.object(quality, "ROOT", root),
        patch.object(quality, "run_commands", run_git),
    ):
        result = quality.main()
    captured = capture.readouterr()
    return result, captured.out + captured.err


def assert_defect(result: tuple[int, str]) -> None:
    """Report only the newly introduced line."""
    status, output = result
    assert status != 0
    assert "sample.txt:2:" in output
    assert "history.txt" not in output


def test_worktree_and_index_are_checked_separately(
    repository: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """An unstaged repair must not hide the defect still in the index."""
    sample = repository / "sample.txt"
    sample.write_bytes(b"first\nsecond \n")
    assert_defect(check_whitespace(repository, capfd))
    git(repository, "add", "sample.txt")
    assert_defect(check_whitespace(repository, capfd))
    sample.write_bytes(b"first\nsecond\n")
    assert_defect(check_whitespace(repository, capfd))
    git(repository, "add", "sample.txt")
    assert check_whitespace(repository, capfd)[0] == 0


def test_push_checks_all_commits_in_a_clean_checkout(
    repository: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """The penultimate commit introduced a defect that the final commit left untouched."""
    before = git(repository, "rev-parse", "HEAD")
    (repository / "sample.txt").write_bytes(b"first\nsecond \n")
    git(repository, "commit", "-qam", "Introduce a defect")
    middle = git(repository, "rev-parse", "HEAD")
    git(repository, "commit", "--allow-empty", "-qm", "Update the tip")
    after = git(repository, "rev-parse", "HEAD")
    assert_defect(check_whitespace(repository, capfd, "push", before, after))
    assert check_whitespace(repository, capfd, "push", middle, after)[0] == 0
    assert check_whitespace(repository, capfd, "push", after, ZERO)[0] == 0


@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_pull_request_and_new_branch_exclude_target_only_edits(
    repository: Path, capfd: pytest.CaptureFixture[str], event: str
) -> None:
    """A target-side fix to history.txt would look like a defect in a two-tip comparison."""
    git(repository, "switch", "-qc", "topic")
    (repository / "sample.txt").write_bytes(b"first\nsecond \n")
    git(repository, "commit", "-qam", "Introduce a defect")
    head = git(repository, "rev-parse", "HEAD")
    git(repository, "switch", "-q", "main")
    (repository / "history.txt").write_bytes(b"fixed\n")
    git(repository, "commit", "-qam", "Fix old whitespace")
    target = git(repository, "rev-parse", "HEAD")
    git(repository, "update-ref", "refs/remotes/origin/main", target)
    base = target if event == "pull_request" else ZERO
    assert_defect(check_whitespace(repository, capfd, event, base, head))


def test_first_default_branch_push_checks_the_initial_tree(
    repository: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """A repository's initial commit has neither a parent nor an earlier default branch."""
    head = git(repository, "rev-parse", "HEAD")
    status, output = check_whitespace(repository, capfd, "push", ZERO, head, "refs/heads/main")
    assert status != 0
    assert "history.txt:1:" in output


def test_new_branch_without_shared_history_checks_the_whole_tree(
    repository: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """An orphan branch has no baseline to exclude."""
    git(repository, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repository, "switch", "-q", "--orphan", "topic")
    (repository / "sample.txt").write_bytes(b"first\nsecond \n")
    git(repository, "add", "sample.txt")
    git(repository, "commit", "-qm", "Start unrelated history")
    head = git(repository, "rev-parse", "HEAD")
    assert_defect(check_whitespace(repository, capfd, "push", ZERO, head))


def test_missing_event_revision_cannot_silently_default_to_head(
    repository: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """A broken CI input must fail before Git can compare HEAD against itself."""
    with pytest.raises(ValueError, match="Missing Git revisions"):
        check_whitespace(repository, capfd, "pull_request", "base", "")

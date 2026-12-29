"""Simulate release retries without contacting GitHub or publishing any package."""

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts.distribution_files import DistributionManifest, sha256
from scripts.github_release import ensure_release, github_request, verify_build

COMMIT = "a" * 40
VERSION = "1.2.3"
WHEEL = f"lclang-{VERSION}-py3-none-any.whl"
SOURCE = f"lclang-{VERSION}.tar.gz"


def test_http_errors_cannot_be_mistaken_for_missing_release_objects() -> None:
    """Only a missing release or ref allows creation, with no automatic retry after failure."""
    with (
        patch("scripts.github_release.HTTPSConnection") as connect,
        patch("scripts.github_release.os") as system,
    ):
        system.environ = {"GH_TOKEN": "fixture", "GITHUB_REPOSITORY": "example/project"}
        connection = connect.return_value
        response = connection.getresponse.return_value
        response.status = 404
        assert github_request("GET", f"releases/tags/{VERSION}", None) is None
        with pytest.raises(RuntimeError, match="HTTP 404"):
            github_request("GET", "releases/42/assets", None)
        response.status = 403
        with pytest.raises(RuntimeError, match="HTTP 403"):
            github_request("GET", f"git/ref/tags/{VERSION}", None)
        connection.getresponse.side_effect = TimeoutError("unknown outcome")
        with pytest.raises(TimeoutError, match="unknown outcome"):
            github_request("POST", "releases/42/assets?name=test", b"file")
        connect.assert_called_with("uploads.github.com", timeout=30)
        assert connection.close.call_count == connection.request.call_count == 4


@dataclass
class Repository:
    """Record each simulated write and reject unknown routes and file replacement."""

    tag: str | None = None
    release: bool = False
    assets: dict[str, str | None] = field(default_factory=dict[str, str | None])
    writes: list[str] = field(default_factory=list[str])
    timeout_after: str | None = None
    move_after: str | None = None
    annotated: bool = False

    def request(self, method: str, path: str, data: bytes | dict[str, object] | None) -> object:
        if method == "GET":
            if path == f"git/ref/tags/{VERSION}":
                if not self.tag:
                    return None
                if self.annotated:
                    return {"object": {"type": "tag", "sha": "c" * 40}}
                return {"object": {"type": "commit", "sha": self.tag}}
            if path == "git/tags/" + "c" * 40:
                return {"object": {"type": "commit", "sha": self.tag}}
            if path == f"releases/tags/{VERSION}":
                if not self.release:
                    return None
                return {
                    "id": 42,
                    "tag_name": VERSION,
                    "name": f"lclang {VERSION}",
                    "body": "Notes\n",
                    "draft": False,
                    "prerelease": False,
                }
            assert path == "releases/42/assets?per_page=100&page=1"
            return [
                {"name": name, "state": "uploaded", "digest": digest}
                for name, digest in self.assets.items()
            ]
        assert method == "POST"
        if path == "git/refs":
            assert self.tag is None and data == {"ref": f"refs/tags/{VERSION}", "sha": COMMIT}
            self.tag = COMMIT
            operation = "tag"
        elif path == "releases":
            assert not self.release and self.tag == COMMIT
            assert isinstance(data, dict)
            assert data["target_commitish"] == COMMIT and data["tag_name"] == VERSION
            assert data["body"] == "Notes\n" and data["name"] == f"lclang {VERSION}"
            self.release = True
            operation = "release"
        else:
            assert self.release and self.tag == COMMIT and isinstance(data, bytes)
            url = urlsplit(path)
            assert url.path == "releases/42/assets"
            operation = parse_qs(url.query)["name"][0]
            assert operation not in self.assets
            self.assets[operation] = "sha256:" + hashlib.sha256(data).hexdigest()
        self.writes.append(operation)
        if operation == self.move_after:
            self.tag = "b" * 40
        if operation == self.timeout_after:
            raise TimeoutError("response lost")
        return {}


@pytest.fixture
def candidate() -> Iterator[tuple[Path, DistributionManifest]]:
    """Keep the fake artifacts and all retries inside one temporary workspace."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for name in (WHEEL, SOURCE):
            (root / name).write_bytes(name.encode())
        yield root, DistributionManifest(
            VERSION, {name: sha256(root / name) for name in (WHEEL, SOURCE)}
        )


def test_release_and_identical_retry(candidate: tuple[Path, DistributionManifest]) -> None:
    """Only the first call creates the tag, release and two verified attachments."""
    repository = Repository()
    ensure_release(repository.request, COMMIT, "Notes\n", *candidate)
    assert repository.writes == ["tag", "release", WHEEL, SOURCE]
    repository.writes.clear()
    repository.annotated = True
    ensure_release(repository.request, COMMIT, "Notes\n", *candidate)
    assert repository.writes == []


@pytest.mark.parametrize("interrupted", ["tag", "release", WHEEL, SOURCE])
def test_retry_uploads_only_missing_assets(
    candidate: tuple[Path, DistributionManifest], interrupted: str
) -> None:
    """The server may commit a write before a request times out."""
    repository = Repository(timeout_after=interrupted)
    with pytest.raises(TimeoutError, match="response lost"):
        ensure_release(repository.request, COMMIT, "Notes\n", *candidate)
    assert repository.writes[-1] == interrupted
    repository.timeout_after = None
    ensure_release(repository.request, COMMIT, "Notes\n", *candidate)
    assert repository.writes == ["tag", "release", WHEEL, SOURCE]


@pytest.mark.parametrize("digest", [None, "sha256:" + "0" * 64])
def test_conflicting_second_asset_prevents_any_write(
    candidate: tuple[Path, DistributionManifest], digest: str | None
) -> None:
    """Check all existing attachments before filling the missing wheel."""
    repository = Repository(tag=COMMIT, release=True, assets={SOURCE: digest})
    with pytest.raises(ValueError, match=SOURCE):
        ensure_release(repository.request, COMMIT, "Notes\n", *candidate)
    assert repository.writes == []


@pytest.mark.parametrize("target", [None, "b" * 40])
def test_release_requires_matching_tag(
    candidate: tuple[Path, DistributionManifest], target: str | None
) -> None:
    """An orphaned or misdirected release cannot trigger tag creation or replacement."""
    repository = Repository(tag=target, release=True)
    with pytest.raises(ValueError, match="tag"):
        ensure_release(repository.request, COMMIT, "Notes\n", *candidate)
    assert repository.writes == []


@pytest.mark.parametrize("step", ["tag", "release", WHEEL])
def test_tag_change_between_writes_stops_publication(
    candidate: tuple[Path, DistributionManifest], step: str
) -> None:
    """A successful early check cannot authorize a later upload after a tag moved."""
    repository = Repository(move_after=step)
    with pytest.raises(ValueError, match="tag"):
        ensure_release(repository.request, COMMIT, "Notes\n", *candidate)
    assert repository.writes[-1] == step


def test_checkout_and_artifacts_must_match_build(
    candidate: tuple[Path, DistributionManifest],
) -> None:
    """The job refuses a new checkout, a stale manifest, or modified release bytes."""
    directory, manifest = candidate
    with (
        patch("scripts.github_release.distribution_manifest", return_value=manifest),
        patch("scripts.github_release.release_notes", return_value=(VERSION, "Notes\n")),
        patch("scripts.github_release.subprocess.check_output", return_value=COMMIT + "\n"),
    ):
        assert verify_build(directory, COMMIT, manifest) == "Notes\n"
        with pytest.raises(ValueError, match="commit"):
            verify_build(directory, "b" * 40, manifest)
        with pytest.raises(ValueError, match="version"):
            verify_build(directory, COMMIT, DistributionManifest("1.2.4", manifest.files))
        with pytest.raises(ValueError, match="manifest"):
            verify_build(directory, COMMIT, DistributionManifest(VERSION, {WHEEL: "altered"}))
    repository = Repository(tag=COMMIT, release=True)
    (directory / WHEEL).write_bytes(b"unexpected")
    with pytest.raises(ValueError, match=WHEEL):
        ensure_release(repository.request, COMMIT, "Notes\n", *candidate)
    assert repository.writes == []

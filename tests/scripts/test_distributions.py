"""Check release candidates and deliberately damaged copies without installing anything."""

import io
import sys
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from scripts.build_package import ROOT, build_package
from scripts.distribution_files import check_sdist, check_wheel, distribution_manifest
from scripts.package_version import read_package_version


@pytest.fixture(scope="module")
def archives() -> Iterator[Path]:
    """Build once with the pinned backend, then keep the originals read-only."""
    with TemporaryDirectory(prefix="package tests ") as directory:
        target = Path(directory) / "dist"
        assert build_package(Path(sys.executable), target) == 0
        yield target


def test_artifacts_match_checkout(archives: Path) -> None:
    """The two checked archives have distinct identities for subsequent jobs."""
    manifest = distribution_manifest(ROOT, archives)
    assert manifest.version == read_package_version(ROOT)
    assert set(manifest.files) == {path.name for path in archives.iterdir()}
    assert len(set(manifest.files.values())) == 2
    for digest in manifest.files.values():
        assert len(bytes.fromhex(digest)) == 32


@pytest.mark.parametrize(
    "damage",
    [
        "marker",
        "report",
        "source",
        "license",
        "readme",
        "record",
        "version",
        "python",
        "dependency",
        "backend-tag",
    ],
)
def test_wheel_rejects_incomplete_or_stale_contents(archives: Path, damage: str) -> None:
    """A plausible filename cannot hide incorrect metadata, payload or RECORD bytes."""
    wheel = next(archives.glob("*.whl"))
    with TemporaryDirectory() as directory:
        broken = Path(directory) / wheel.name
        with zipfile.ZipFile(wheel) as original, zipfile.ZipFile(broken, "w") as output:
            for name in original.namelist():
                data = original.read(name)
                if damage == "marker" and name == "lclang/py.typed":
                    continue
                if damage == "source" and name == "lclang/__init__.py":
                    data += b"# stale\n"
                if damage == "license" and name.endswith("/licenses/LICENSE"):
                    data = b"other license"
                if name.endswith("/METADATA"):
                    if damage == "readme":
                        data += b"extra"
                    if damage == "version":
                        data = data.replace(b"\nVersion: ", b"\nVersion: 0.")
                    if damage == "python":
                        data = data.replace(b">=3.14", b">=3.13")
                    if damage == "dependency":
                        data = b"Requires-Dist: unrelated\n" + data
                if damage == "record" and name.endswith("/RECORD"):
                    data = data.replace(b"sha256=", b"sha256=B", 1)
                if damage == "backend-tag" and name.endswith("/WHEEL"):
                    data = data.replace(b"py3-none-any", b"cp314-none-any")
                output.writestr(name, data)
            if damage == "report":
                output.writestr("reports/tests.xml", "private")
        with pytest.raises(
            ValueError,
            match={
                "marker": "py.typed",
                "report": "reports/tests.xml",
                "source": "__init__.py",
                "license": "LICENSE",
                "readme": "README",
                "record": "RECORD",
                "version": "Version",
                "python": "Requires-Python",
                "dependency": "Requires-Dist",
                "backend-tag": "Tag",
            }[damage],
        ):
            check_wheel(ROOT, broken)


@pytest.mark.parametrize("damage", ["marker", "report", "symlink", "duplicate"])
def test_sdist_rejects_surprises_before_extraction(archives: Path, damage: str) -> None:
    """Reject missing markers, unrelated files and nonregular or duplicate entries."""
    archive = next(archives.glob("*.tar.gz"))
    with TemporaryDirectory() as directory:
        broken = Path(directory) / archive.name
        with tarfile.open(archive) as original, tarfile.open(broken, "w:gz") as output:
            for member in original:
                if damage == "marker" and member.name.endswith("py.typed"):
                    continue
                output.addfile(member, original.extractfile(member))
            root = "lclang-" + read_package_version(ROOT)
            if damage == "report":
                output.addfile(tarfile.TarInfo(f"{root}/reports/tests.xml"), io.BytesIO())
            if damage == "symlink":
                link = tarfile.TarInfo(f"{root}/unexpected")
                link.type = tarfile.SYMTYPE
                link.linkname = "../other"
                output.addfile(link)
            if damage == "duplicate":
                output.addfile(tarfile.TarInfo(f"{root}/LICENSE"), io.BytesIO())
        with pytest.raises(
            ValueError,
            match={
                "marker": "py.typed",
                "report": "reports/tests.xml",
                "symlink": "regular",
                "duplicate": "duplicate",
            }[damage],
        ):
            check_sdist(ROOT, broken)

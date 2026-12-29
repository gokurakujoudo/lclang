"""Compare the wheel and source distribution with their verified checkout."""

import base64
import csv
import hashlib
import io
import stat
import tarfile
import zipfile
from dataclasses import dataclass
from email.parser import BytesHeaderParser
from pathlib import Path

from scripts.package_version import read_package_version


@dataclass(frozen=True)
class DistributionManifest:
    """Identify the two immutable files handed from build to release."""

    version: str
    files: dict[str, str]


def sha256(path: Path) -> str:
    """Return the lowercase hex digest of a local distribution."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require_members(actual: list[str], expected: set[str]) -> None:
    """Reject ambiguous paths and give the exact missing or unexpected names."""
    if len(actual) != len(set(actual)):
        raise ValueError("duplicate archive member")
    if differences := set(actual) ^ expected:
        raise ValueError(f"unexpected or missing files: {sorted(differences)}")


def source_files(root: Path) -> dict[str, Path]:
    """List shipped modules relative to the wheel root, including the typing marker."""
    source = root / "src"
    package = source / "lclang"
    modules = {path.relative_to(source).as_posix(): path for path in package.rglob("*.py")}
    return {**modules, "lclang/py.typed": package / "py.typed"}


def check_contents(files: dict[str, bytes], sources: dict[str, Path]) -> None:
    """Reject stale code, metadata inputs or license text."""
    for name, path in sources.items():
        if files[name] != path.read_bytes():
            raise ValueError(f"archive does not match checkout: {name}")


def check_headers(data: bytes, required: dict[str, str]) -> None:
    """Require every expected field exactly once."""
    headers = BytesHeaderParser().parsebytes(data)
    for field, value in required.items():
        if headers.get_all(field, []) != [value]:
            raise ValueError(f"invalid {field}, expected {value!r}")
    if "Requires-Dist" in headers:
        raise ValueError("unexpected runtime dependency in Requires-Dist")


def check_metadata(root: Path, data: bytes) -> None:
    """Compare both metadata formats against the same project contract."""
    headers, _, body = data.replace(b"\r\n", b"\n").partition(b"\n\n")
    check_headers(
        headers,
        {
            "Name": "lclang",
            "Version": read_package_version(root),
            "Requires-Python": ">=3.14",
            "License-Expression": "MIT",
            "License-File": "LICENSE",
            "Description-Content-Type": "text/markdown",
        },
    )
    if body.decode("utf-8") != (root / "README.md").read_text(encoding="utf-8"):
        raise ValueError("package description does not match README.md")


def check_record(files: dict[str, bytes], record: str) -> None:
    """Verify the wheel's complete installation manifest and every payload digest."""
    expected: dict[str, tuple[str, str]] = {}
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        expected[name] = ("", "") if name == record else ("sha256=" + digest, str(len(data)))
    for name, recorded_digest, size in csv.reader(io.StringIO(files[record].decode("utf-8"))):
        if expected.pop(name, None) != (recorded_digest, size):
            raise ValueError(f"invalid RECORD entry for {name}")
    if expected:
        raise ValueError(f"incomplete RECORD: {sorted(expected)}")


def check_wheel(root: Path, wheel: Path) -> None:
    """Validate the pure Python wheel, including every file the installer will see."""
    metadata = f"lclang-{read_package_version(root)}.dist-info"
    sources = {**source_files(root), f"{metadata}/licenses/LICENSE": root / "LICENSE"}
    expected = set(sources) | {f"{metadata}/{key}" for key in ("METADATA", "WHEEL", "RECORD")}
    with zipfile.ZipFile(wheel) as archive:
        require_members(archive.namelist(), expected)
        if any(stat.S_ISLNK(info.external_attr >> 16) for info in archive.infolist()):
            raise ValueError("wheel contains a symbolic link")
        files = {name: archive.read(name) for name in expected}
    check_contents(files, sources)
    check_metadata(root, files[f"{metadata}/METADATA"])
    check_headers(files[f"{metadata}/WHEEL"], {"Tag": "py3-none-any", "Root-Is-Purelib": "true"})
    check_record(files, f"{metadata}/RECORD")


def check_sdist(root: Path, sdist: Path) -> None:
    """Check all paths and file types before exposing the archive to the build backend."""
    prefix = f"lclang-{read_package_version(root)}/"
    sources = {prefix + "src/" + name: path for name, path in source_files(root).items()}
    for name in ("LICENSE", "README.md", "pyproject.toml"):
        sources[prefix + name] = root / name
    with tarfile.open(sdist, "r:gz") as archive:
        if any(not member.isfile() for member in archive):
            raise ValueError("source distribution must contain only regular files")
        # Hatchling includes the checkout's ignore rules when it discovers a VCS root.
        if prefix + ".gitignore" in archive.getnames():
            sources[prefix + ".gitignore"] = root / ".gitignore"
        require_members(archive.getnames(), set(sources) | {prefix + "PKG-INFO"})
        files: dict[str, bytes] = {}
        for member in archive:
            content = archive.extractfile(member)
            if content is None:
                raise ValueError(f"unreadable member: {member.name}")
            with content:
                files[member.name] = content.read()
    check_contents(files, sources)
    check_metadata(root, files[prefix + "PKG-INFO"])


def distribution_manifest(root: Path, directory: Path) -> DistributionManifest:
    """Identify exactly one validated wheel and one matching source archive."""
    version = read_package_version(root)
    wheel = directory / f"lclang-{version}-py3-none-any.whl"
    sdist = directory / f"lclang-{version}.tar.gz"
    require_members([item.name for item in directory.iterdir()], {wheel.name, sdist.name})
    if any(path.is_symlink() or not path.is_file() for path in (wheel, sdist)):
        raise ValueError("distributions must be regular files")
    check_wheel(root, wheel)
    check_sdist(root, sdist)
    return DistributionManifest(version, {path.name: sha256(path) for path in (wheel, sdist)})

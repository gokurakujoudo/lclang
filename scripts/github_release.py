"""Complete the GitHub Release after PyPI succeeds, without replacing published data."""

import hashlib
import json
import os
import subprocess
from collections.abc import Callable, Set
from http.client import HTTPSConnection
from pathlib import Path
from typing import cast
from urllib.parse import urlencode

from scripts.distribution_files import DistributionManifest, distribution_manifest
from scripts.release_notes import ROOT, release_notes

type Payload = bytes | dict[str, object] | None
type Request = Callable[[str, str, Payload], object]


def github_request(method: str, path: str, payload: Payload) -> object:
    """Send one bounded request to GitHub, without redirecting tokens or retrying writes."""
    binary = isinstance(payload, bytes)
    host = "uploads.github.com" if binary else "api.github.com"
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "User-Agent": "lclang-release",
        "Content-Type": "application/octet-stream" if binary else "application/json",
    }
    data = json.dumps(payload).encode() if isinstance(payload, dict) else payload
    connection = HTTPSConnection(host, timeout=30)
    try:
        connection.request(
            method, f"/repos/{os.environ['GITHUB_REPOSITORY']}/{path}", data, headers
        )
        response = connection.getresponse()
        body = response.read()
        if (
            response.status == 404
            and method == "GET"
            and path.startswith(("git/ref/", "releases/tags/"))
        ):
            return None
        if response.status != (200 if method == "GET" else 201):
            raise RuntimeError(f"{method} {path} returned HTTP {response.status}")
        return json.loads(body)
    finally:
        connection.close()


def read_object(response: object) -> dict[str, object]:
    """Reject missing or malformed responses instead of treating them as empty state."""
    if not isinstance(response, dict):
        raise ValueError("expected a GitHub object")
    return cast(dict[str, object], response)


def tag_target(request: Request, version: str) -> str | None:
    """Resolve lightweight and annotated tags to their final commit."""
    ref = request("GET", f"git/ref/tags/{version}", None)
    if ref is None:
        return None
    seen: set[str] = set()
    target = read_object(read_object(ref)["object"])
    while True:
        sha = target["sha"]
        if not isinstance(sha, str) or sha in seen:
            raise ValueError(f"invalid tag chain for {version}")
        if target["type"] == "commit":
            return sha
        if target["type"] != "tag":
            raise ValueError(f"tag {version} does not resolve to a commit")
        seen.add(sha)
        tag = request("GET", f"git/tags/{sha}", None)
        target = read_object(read_object(tag)["object"])


def require_tag(request: Request, version: str, commit: str) -> None:
    """Recheck the remote ref directly before each release write."""
    if tag_target(request, version) != commit:
        raise ValueError(f"tag {version} no longer points at {commit}")


def check_release(response: object, version: str, notes: str) -> int:
    """Return the existing release ID only if it describes the same stable version."""
    release = read_object(response)
    identifier = release["id"]
    if (
        type(identifier) is not int
        or release["tag_name"] != version
        or release["name"] != f"lclang {version}"
        or str(release["body"]).replace("\r\n", "\n").strip() != notes.strip()
        or release["draft"] is not False
        or release["prerelease"] is not False
    ):
        raise ValueError(f"existing release metadata conflicts with {version}")
    return identifier


def matching_assets(request: Request, identifier: int, manifest: DistributionManifest) -> Set[str]:
    """Check every page before authorizing an upload, including the last expected file."""
    matching: set[str] = set()
    page = 1
    while True:
        path = f"releases/{identifier}/assets?per_page=100&page={page}"
        response = request("GET", path, None)
        if not isinstance(response, list):
            raise ValueError("expected an asset list")
        assets = cast(list[object], response)
        for item in assets:
            asset = read_object(item)
            name = str(asset["name"])
            if name in manifest.files:
                if (
                    name in matching
                    or asset.get("state") != "uploaded"
                    or asset.get("digest") != "sha256:" + manifest.files[name]
                ):
                    raise ValueError(f"unverified or conflicting release asset: {name}")
                matching.add(name)
        if len(assets) < 100:
            return matching
        page += 1


def ensure_release(
    request: Request, commit: str, notes: str, directory: Path, manifest: DistributionManifest
) -> None:
    """Create missing objects and verify the resulting release, without editing any object."""
    files = {name: (directory / name).read_bytes() for name in manifest.files}
    for name, data in files.items():
        if hashlib.sha256(data).hexdigest() != manifest.files[name]:
            raise ValueError(f"artifact changed after verification: {name}")
    version = manifest.version
    release_path = f"releases/tags/{version}"
    existing = request("GET", release_path, None)
    target = tag_target(request, version)
    if existing is None and target is None:
        request("POST", "git/refs", {"ref": f"refs/tags/{version}", "sha": commit})
    elif target != commit:
        raise ValueError(f"unexpected target for tag {version}: {target}")
    if existing is None:
        require_tag(request, version, commit)
        request(
            "POST",
            "releases",
            {
                "tag_name": version,
                "target_commitish": commit,
                "name": f"lclang {version}",
                "body": notes,
                "make_latest": "true",
            },
        )
        existing = request("GET", release_path, None)
    identifier = check_release(existing, version, notes)
    uploaded = matching_assets(request, identifier, manifest)
    for name, data in files.items():
        if name not in uploaded:
            require_tag(request, version, commit)
            query = urlencode({"name": name})
            request("POST", f"releases/{identifier}/assets?{query}", data)
    require_tag(request, version, commit)
    final_id = check_release(request("GET", release_path, None), version, notes)
    if final_id != identifier or matching_assets(request, final_id, manifest) != files.keys():
        raise ValueError(f"incomplete or replaced release {version}")


def verify_build(directory: Path, commit: str, manifest: DistributionManifest) -> str:
    """Fail before remote access if the checkout, notes or downloaded build changed."""
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, encoding="ascii")
    if head.strip() != commit:
        raise ValueError("release checkout does not match the publishing commit")
    version, notes = release_notes(ROOT)
    if version != manifest.version:
        raise ValueError("package version does not match the release")
    if distribution_manifest(ROOT, directory) != manifest:
        raise ValueError("downloaded distributions do not match the verified build manifest")
    return notes


if __name__ == "__main__":
    artifacts = ROOT / "dist"
    sha = os.environ["GITHUB_SHA"]
    verified = DistributionManifest(**json.loads(os.environ["DISTRIBUTION_MANIFEST"]))
    release_body = verify_build(artifacts, sha, verified)
    ensure_release(github_request, sha, release_body, artifacts, verified)

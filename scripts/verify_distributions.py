"""Install and check both release candidates without adding packages to the build environment."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tomllib
import venv
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.build_package import ROOT, build_command
from scripts.distribution_files import DistributionManifest, check_wheel, distribution_manifest
from tests.documentation.examples import marked_blocks

CHECK_INSTALL = """
import sys
from importlib import metadata
from pathlib import Path

import lclang.utils
assert "lclang.lang" not in sys.modules
from lclang import __file__
from lclang.__version__ import __version__

assert __version__ == metadata.version("lclang") == sys.argv[1]
assert Path(__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert Path(__file__).with_name("py.typed").is_file()
assert [p.name for p in metadata.distributions()] == ["lclang"]
"""


def run_command(command: list[str] | tuple[str, ...], cwd: Path) -> str:
    """Keep both the package import path and the type checker search path clean."""
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "MYPYPATH", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        command, cwd=cwd, env=environment, capture_output=True, encoding="utf-8", timeout=180
    )
    if result.returncode:
        raise RuntimeError(
            f"{command[0]} exited {result.returncode}\n{result.stdout}{result.stderr}"
        )
    return result.stdout


def read_order_example(root: Path) -> str:
    """Run the README's exact order example even if authors reorder the other examples."""
    markdown = (root / "README.md").read_text(encoding="utf-8")
    (order,) = (block for block in marked_blocks(markdown) if "ORDER = define_module(" in block)
    return order


def check_install(wheel: Path, expected_version: str) -> None:
    """Point the host's checkers at an otherwise empty consumer environment."""
    with TemporaryDirectory(prefix="lclang consumer ") as directory:
        work = Path(directory)
        environment = work / "environment"
        venv.EnvBuilder(with_pip=False).create(environment)
        python = str(environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        host = [sys.executable, "-I", "-X", "utf8", "-m"]
        run_command(
            [
                *host,
                "pip",
                "--isolated",
                "--python",
                python,
                "install",
                "--no-index",
                "--no-deps",
                "--no-cache-dir",
                str(wheel),
            ],
            work,
        )
        isolated = [python, "-I", "-X", "utf8"]
        run_command([*isolated, "-c", CHECK_INSTALL, expected_version], work)
        run_command([*isolated, "-c", read_order_example(ROOT)], work)
        help_text = run_command([*isolated, "-m", "lclang.cli", "--help"], work)
        if "eval_lcl" not in help_text or "parse_lcl" not in help_text:
            raise ValueError("installed CLI help is missing language commands")
        consumer = "installed_consumer.py"
        shutil.copyfile(ROOT / "tests" / "typing" / consumer, work / consumer)
        run_command([*isolated, consumer], work)
        run_command(
            [
                *host,
                "mypy",
                "--strict",
                "--python-executable",
                python,
                consumer,
            ],
            work,
        )
        (work / "pyrightconfig.json").write_text(
            json.dumps({"typeCheckingMode": "strict", "include": [consumer]}), encoding="utf-8"
        )
        run_command([*host, "pyright", "--pythonpath", python], work)


def verify_distributions(directory: Path) -> DistributionManifest:
    """Check two isolated installs, rebuilding the second wheel from the sdist."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    if project["build-system"]["requires"] != [f"hatchling=={version('hatchling')}"]:
        raise ValueError("the build environment must use the pinned Hatchling version")
    directory = directory.resolve()
    manifest = distribution_manifest(ROOT, directory)
    wheel = next(directory.glob("*.whl"))
    check_install(wheel, manifest.version)
    with TemporaryDirectory(prefix="lclang rebuild ") as directory_name:
        workspace = Path(directory_name)
        with tarfile.open(next(directory.glob("*.tar.gz"))) as archive:
            archive.extractall(workspace, filter="data")
        output = workspace / "dist"
        source = workspace / f"lclang-{manifest.version}"
        run_command(build_command(Path(sys.executable), output, "wheel"), source)
        rebuilt = output / wheel.name
        check_wheel(ROOT, rebuilt)
        check_install(rebuilt, manifest.version)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(asdict(verify_distributions(args.dist)), sort_keys=True))

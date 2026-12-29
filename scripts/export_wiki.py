"""Publish tested Markdown as flat GitHub Wiki pages without changing examples."""

import argparse
import subprocess
from pathlib import Path
from urllib.parse import quote

from scripts.document_links import REPOSITORY, ROOT, repository_url, rewrite_local_links

WIKI = f"{REPOSITORY}/wiki"


def page_name(relative: Path) -> str:
    """Map a path relative to docs to a unique, stable Wiki page name."""
    indexes = {
        "README.md": "Home",
        "tutorials/README.md": "Tutorials",
        "reference/README.md": "Reference",
        "development/README.md": "Development",
    }
    return indexes.get(relative.as_posix(), "-".join(relative.with_suffix("").parts))


def rewrite_links(text: str, source: Path, root: Path, ref: str) -> str:
    """Resolve local prose links to Wiki pages or versioned repository files.

    :param text: Original Markdown including exact executable examples.
    :param source: Absolute Markdown source path.
    :param root: Absolute repository path.
    :param ref: Source revision used for non-document links.
    :returns: Markdown with only local prose link destinations replaced.
    :raises ValueError: If a local destination is absent or outside the repository.
    """

    def destination(path: Path) -> str:
        if path.suffix == ".md" and path.is_relative_to(root / "docs"):
            return f"{WIKI}/{quote(page_name(path.relative_to(root / 'docs')))}"
        return repository_url(path, root, ref)

    return rewrite_local_links(text, source, root, destination)


def export_wiki(root: Path, output: Path, ref: str) -> list[Path]:
    """Write Wiki pages and navigation, preserving unrelated checkout files.

    :param root: Repository containing canonical Markdown in docs.
    :param output: Export directory or an existing Wiki checkout.
    :param ref: Revision identifying the exact documentation source.
    :returns: Generated Markdown paths, including navigation and footer.
    :raises ValueError: If names collide, links break, or output overlaps sources.
    """
    root, output = root.resolve(), output.resolve()
    if output == root or output.is_relative_to(root / "docs") or root.is_relative_to(output):
        raise ValueError("Wiki output must not overlap documentation sources")
    pages: dict[str, str] = {}
    for source in sorted((root / "docs").rglob("*.md")):
        name = page_name(source.relative_to(root / "docs"))
        if name.casefold() in {key.casefold() for key in pages}:
            raise ValueError(f"Duplicate Wiki page: {name}")
        content = rewrite_links(source.read_text(encoding="utf-8"), source, root, ref)
        origin = repository_url(source, root, ref)
        pages[name] = f"{content.rstrip()}\n\n---\n[Edit the tested source]({origin}).\n"
    pages["_Sidebar"] = (
        '<img src="https://gokurakujoudo.github.io/lclang/assets/logo.png" '
        'width="40" height="40" alt="lclang logo">\n\n'
        f"[Home]({WIKI}/Home)\n\n[Quick start]({WIKI}/quick-start)\n\n"
        f"[Tutorial series]({WIKI}/Tutorials)\n\n[Reference]({WIKI}/Reference)\n\n"
        f"[Development]({WIKI}/Development)\n\n"
        "[Project website](https://gokurakujoudo.github.io/lclang/)\n"
    )
    pages["_Footer"] = (
        f"Published from [{ref[:12]}]({REPOSITORY}/tree/{quote(ref, safe='')}). "
        "Documentation is maintained and tested in the source repository.\n"
    )
    output.mkdir(parents=True, exist_ok=True)
    for name, content in pages.items():
        (output / f"{name}.md").write_text(content, encoding="utf-8")
    return [output / f"{name}.md" for name in pages]


def main() -> None:
    """Export the current checked-out documentation to the requested directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    ref = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    paths = export_wiki(ROOT, args.output, ref)
    print(f"Exported {len(paths)} Wiki files to {args.output}")


if __name__ == "__main__":
    main()

"""Derive site navigation from the canonical documentation inventory."""

import re
from pathlib import Path

from markdown_it import MarkdownIt


def read_tutorial_chapters(introduction: Path) -> list[Path]:
    """Read the marked ordered list, ignoring recommendations outside it."""
    text = introduction.read_text(encoding="utf-8")
    contents = text.partition("<!-- lclang-tutorial-contents -->")[2]
    tokens = iter(MarkdownIt().parse(contents))
    first = next(tokens, None)
    if first is None or first.type != "ordered_list_open":
        raise ValueError("Missing ordered tutorial contents")
    chapters: list[Path] = []
    for token in tokens:
        if token.type == "ordered_list_close" and token.level == first.level:
            break
        for child in token.children or []:
            href = str(child.attrGet("href") or "")
            if child.type == "link_open" and re.fullmatch(r"\d\d-[\w-]+\.md", href):
                chapters.append(Path(href))
    if len(chapters) != len(set(chapters)):
        raise ValueError("Duplicate chapter in tutorial contents")
    return chapters


def documentation_groups(root: Path) -> dict[str, list[Path]]:
    """Discover pages, taking tutorial order only from its canonical table of contents."""
    docs = root / "docs"
    introduction = Path("tutorials/README.md")
    chapters = read_tutorial_chapters(docs / introduction)
    groups = {
        "Getting started": [Path("README.md"), Path("installation.md"), Path("quick-start.md")],
        "Tutorials": [introduction, *(introduction.parent / path for path in chapters)],
    }
    for name, folder in (("Reference", "reference"), ("Development", "development")):
        groups[name] = [
            Path(folder) / "README.md",
            *(
                path.relative_to(docs)
                for path in sorted((docs / folder).glob("*.md"))
                if path.name != "README.md"
            ),
        ]
    found = [page for pages in groups.values() for page in pages]
    if set(found) != {path.relative_to(docs) for path in docs.rglob("*.md")}:
        raise ValueError("Every documentation page must appear in navigation")
    return groups

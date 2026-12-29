"""Check the Markdown that readers see in GitHub and the package description."""

from collections.abc import Iterable
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

# Python-Markdown ships its heading slugifier without a py.typed marker.
from markdown.extensions.toc import slugify_unicode  # type: ignore[import-untyped]
from markdown_it import MarkdownIt

from scripts.document_links import REPOSITORY
from scripts.export_wiki import WIKI

SITE = "https://gokurakujoudo.github.io/lclang/"


class MarkdownPage(HTMLParser):
    """Read rendered links, images and headings, including inline code and raw HTML."""

    def __init__(self, path: Path) -> None:
        """Read Markdown as HTML so code, images and nested links follow rendering rules."""
        super().__init__()
        self.links: list[str] = []
        self.anchors: set[str] = set()
        self.heading: list[str] | None = None
        self.feed(MarkdownIt().enable("table").render(path.read_text(encoding="utf-8")))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in {"a", "img"} and (url := values.get("href") or values.get("src")):
            self.links.append(url)
        if identifier := values.get("id") or values.get("name"):
            self.anchors.add(identifier)
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.heading = []

    def handle_data(self, data: str) -> None:
        if self.heading is not None:
            self.heading.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.heading is None or tag not in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            return
        # Preview GitHub's duplicate suffixes separately from MkDocs' actual HTML IDs.
        base = slugify_unicode("".join(self.heading), "-")
        candidate = base
        number = 0
        while candidate in self.anchors:
            number += 1
            candidate = f"{base}-{number}"
        self.anchors.add(candidate)
        self.heading = None


def check_repository_url(source: Path, url: str, root: Path) -> None:
    """Check a revision-qualified GitHub link against this checkout."""
    link = urlsplit(url)
    revision, _, relative = link.path.split("/blob/", 1)[1].partition("/")
    target = (root / unquote(relative)).resolve()
    assert revision and target.is_relative_to(root) and target.is_file(), (source, url)
    if link.fragment and target.suffix == ".md":
        assert unquote(link.fragment) in MarkdownPage(target).anchors, (source, url)


def check_markdown_links(sources: Iterable[Path], root: Path, wiki: Path | None = None) -> None:
    """Resolve repository files, flat Wiki pages and their heading fragments offline."""
    pages = {source: MarkdownPage(source) for source in sources}
    for source, page in list(pages.items()):
        for url in page.links:
            link = urlsplit(url)
            if url.startswith(f"{REPOSITORY}/blob/"):
                check_repository_url(source, url, root)
                continue
            elif wiki is not None and url.startswith(f"{WIKI}/"):
                target = wiki / f"{unquote(link.path.split('/wiki/', 1)[1])}.md"
                boundary = wiki
            elif link.scheme or link.netloc:
                continue
            else:
                assert not link.path or (wiki is None and source.parent != root), (source, url)
                target = source.parent / unquote(link.path) if link.path else source
                boundary = wiki or root
            target = target.resolve()
            assert target.is_relative_to(boundary) and target.is_file(), (source, url)
            if link.fragment and target.suffix == ".md":
                if target not in pages:
                    pages[target] = MarkdownPage(target)
                assert unquote(link.fragment) in pages[target].anchors, (source, url)

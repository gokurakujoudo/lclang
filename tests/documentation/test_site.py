"""Generated documentation preserves source and has complete, portable navigation."""

import json
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

import pytest
from markdown_it import MarkdownIt

from scripts.build_site import build_site
from scripts.document_links import REPOSITORY, ROOT
from scripts.site_navigation import documentation_groups
from tests.documentation.navigation import SITE, MarkdownPage, check_repository_url


class SiteParser(HTMLParser):
    """Collect navigation, resource URLs, unique anchors and exact fenced source."""

    def __init__(self, path: Path) -> None:
        """Parse one generated page for the structural acceptance checks."""
        super().__init__()
        self.links: list[str] = []
        self.menu_links: list[str] = []
        self.in_menu = False
        self.ids: set[str] = set()
        self.blocks: list[str] = []
        self.in_pre = False
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "nav":
            self.in_menu = True
        if identifier := values.get("id"):
            assert identifier not in self.ids, identifier
            self.ids.add(identifier)
        if tag in {"a", "link", "script", "img"} and (
            link := values.get("href") or values.get("src")
        ):
            self.links.append(link)
            if self.in_menu:
                self.menu_links.append(link)
        if tag == "img":
            assert "alt" in values
        if tag == "pre":
            self.in_pre = True
            self.blocks.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "nav":
            self.in_menu = False
        if tag == "pre":
            self.in_pre = False

    def handle_data(self, data: str) -> None:
        if self.in_pre:
            self.blocks[-1] += data


def test_complete_site_links_anchors_assets_and_examples() -> None:
    """Every page, search result and resource resolves under a nested Pages base path."""
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        for folder in ("docs", "site"):
            shutil.copytree(ROOT / folder, root / folder)
        shutil.copyfile(ROOT / "pyproject.toml", root / "pyproject.toml")
        # Repository links in guides are validated against their real source files.
        for folder in ("src", "tests", "scripts"):
            shutil.copytree(
                ROOT / folder,
                root / folder,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        for name in ("README.md", "CHANGELOG.md", "LICENSE", "AGENTS.md", "mkdocs.yml"):
            shutil.copyfile(ROOT / name, root / name)
        output = root / "build/lclang"
        sample = root / "docs/README.md"
        sample.write_text(
            sample.read_text(encoding="utf-8")
            + (
                "\n## Highlighting examples\n\n[Second](#highlighting-examples_1)\n\n"
                "## Highlighting examples\n\n"
                '```python\n\nasync def greet():\n\treturn "<script>&雪"\n\n```\n\n'
                "```lcl\ntrue if item?.value ?? null else false\n```\n\n"
                '```lclcfg\nusing "base.lclcfg"\nport: 8443 # default\n```\n\n'
                "```unknown-language\n<script>unsafe</script>\n```\n"
            ),
            encoding="utf-8",
        )
        paths = build_site(root, output, "revision")
        parsed = {path.resolve(): SiteParser(path) for path in output.rglob("*.html")}
        assert len(paths) == len(list((root / "docs").rglob("*.md")))
        chapters = sorted((output / "tutorials").glob("[0-9][0-9]-*.html"))
        home_links = parsed[(output / "index.html").resolve()].menu_links
        assert [url for url in home_links if re.match(r"tutorials/\d\d-", url)] == [
            path.relative_to(output).as_posix() for path in chapters
        ]
        # Package links have no local base. Check them against the same generated HTML.
        for path in [*paths, root / "README.md", root / "CHANGELOG.md"]:
            links = parsed[path].links if path in parsed else MarkdownPage(path).links
            for url in links:
                link = urlsplit(url)
                if url.startswith(SITE):
                    target = (output / unquote(urlsplit(url.removeprefix(SITE)).path)).resolve()
                elif url.startswith(f"{REPOSITORY}/blob/"):
                    check_repository_url(path, url, root)
                    continue
                elif link.scheme or link.netloc:
                    continue
                else:
                    target = (path.parent / unquote(link.path)).resolve() if link.path else path
                if target.is_dir():
                    target /= "index.html"
                assert target.is_relative_to(output), (path, url)
                assert target.is_file(), (path, url)
                if link.fragment:
                    assert unquote(link.fragment) in parsed[target].ids, (path, url)
            if path not in parsed:
                continue
            page = parsed[path]
            relative = path.relative_to(output)
            source = root / "docs" / relative.with_suffix(".md")
            if relative.name == "index.html":
                source = source.with_name("README.md")
            tokens = MarkdownIt().parse(source.read_text(encoding="utf-8"))
            assert page.blocks == [
                token.content for token in tokens if token.type in {"fence", "code_block"}
            ]
        search = json.loads((output / "search/search_index.json").read_text(encoding="utf-8"))
        assert any("recalculate" in entry["text"] for entry in search["docs"])
        for entry in search["docs"]:
            link = urlsplit(str(entry["location"]))
            target = (output / (link.path or "index.html")).resolve()
            assert target in parsed
            if link.fragment:
                assert link.fragment in parsed[target].ids
        assert (output / "assets/logo.png").is_file()
        assert (output / ".nojekyll").is_file()
        home = (output / "index.html").read_text(encoding="utf-8")
        assert 'class="wy-nav-side' in home
        assert '<span class="k">async' in home
        assert '<span class="kc">true' in home
        assert '<span class="s' in home
        assert "&lt;script&gt;unsafe&lt;/script&gt;" in home
        assert "<script>unsafe</script>" not in home
        assert (output / "assets/logo.png").read_bytes() == (
            ROOT / "site/assets/logo.png"
        ).read_bytes()
        assert "assets/favicon.png" in home
        assert (output / "syntax.css").read_bytes() == (ROOT / "site/syntax.css").read_bytes()
        assert (output / "copy-code.js").read_bytes() == (ROOT / "site/copy-code.js").read_bytes()
        assert not (output / "overrides/main.html").exists()
        guide = (output / "development/index.html").read_text(encoding="utf-8")
        assert "github.com/gokurakujoudo/lclang/blob/revision/" in guide
        with pytest.raises(ValueError, match="subdirectory"):
            build_site(root, root / "docs", "revision")


def test_navigation_requires_all_pages_and_follows_tutorial_index() -> None:
    """New unlisted chapters fail instead of silently disappearing from the site."""
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        shutil.copytree(ROOT / "docs", root / "docs")
        tutorials = root / "docs/tutorials"
        introduction = tutorials / "README.md"
        chapters = sorted(tutorials.glob("[0-9][0-9]-*.md"))
        text = introduction.read_text(encoding="utf-8")
        introduction.write_text(
            f"1. [See this first]({chapters[-1].name})\n\n{text}\n\n"
            f"1. [Another recommendation]({chapters[0].name})\n",
            encoding="utf-8",
        )
        groups = documentation_groups(root)
        assert [p.name for p in groups["Tutorials"]] == [
            introduction.name,
            *(p.name for p in chapters),
        ]
        (tutorials / "99-unlisted.md").write_text("# Unlisted", encoding="utf-8")
        introduction.write_text(text + "\n1. [Outside](99-unlisted.md)\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Every documentation page"):
            documentation_groups(root)
        introduction.write_text(
            "<!-- lclang-tutorial-contents -->\n\n"
            f"1. [First]({chapters[0].name})\n2. [Again]({chapters[0].name})\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="Duplicate chapter"):
            documentation_groups(root)
        introduction.write_text("# Empty", encoding="utf-8")
        with pytest.raises(ValueError, match="ordered tutorial contents"):
            documentation_groups(root)


def test_copy_button_layout_and_visibility_contract() -> None:
    """Copy controls share the first line and support hover, focus, touch and print."""
    css = (ROOT / "site/syntax.css").read_text(encoding="utf-8")

    def get_declarations(selector: str, source: str = css) -> dict[str, str]:
        match = re.search(rf"{re.escape(selector)}(?:\s*,[^{{}}]+)?\s*\{{([^{{}}]*)\}}", source)
        assert match is not None, selector
        return dict(
            (name.strip(), value.strip())
            for declaration in match[1].split(";")
            if declaration.strip()
            for name, value in [declaration.split(":", 1)]
        )

    code = get_declarations(".rst-content div.highlight pre")
    button = get_declarations(".copy-code")
    assert code["padding"] == button["top"] == "16px"
    assert "padding-top" not in css
    assert button["position"] == "absolute"
    assert button["opacity"] == "0"
    assert button["pointer-events"] == "none"
    for selector in (
        ".rst-content div.highlight:hover > .copy-code",
        ".rst-content div.highlight:focus-within > .copy-code",
    ):
        visible = get_declarations(selector)
        assert visible["opacity"] == "1"
        assert visible["pointer-events"] == "auto"
    touch = css.split("@media (hover: none)", 1)[1]
    visible = get_declarations(".copy-code", touch)
    assert visible["opacity"] == "1"
    assert visible["pointer-events"] == "auto"
    assert get_declarations(".copy-code", css.split("@media print", 1)[1])["display"] == "none"
    assert "outline" in get_declarations(".copy-code:focus-visible")


def test_copy_feedback_is_available_without_clipboard_access() -> None:
    """Register a live region and leave a manual selection path for blocked writes."""
    script = (ROOT / "site/copy-code.js").read_text(encoding="utf-8")
    assert 'setAttribute("role", "status")' in script
    assert 'setAttribute("aria-live", "polite")' in script
    assert "writeText(code.textContent)" in script
    assert "selectNodeContents(code)" in script
    assert 'setData("text/plain", code.textContent)' in script
    assert "Copy manually" in script

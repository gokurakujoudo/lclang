"""Compare site and Wiki treatment of the same Markdown source."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from mkdocs.config.defaults import MkDocsConfig
from mkdocs.structure.files import File, Files
from mkdocs.structure.pages import Page

from scripts.document_links import REPOSITORY
from scripts.export_wiki import WIKI, rewrite_links
from scripts.mkdocs_hooks import on_page_markdown


def test_publishers_rewrite_only_parsed_destinations() -> None:
    """Preserve code samples, titles, escapes and query strings in the same paragraph."""
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        docs = root / "docs"
        docs.mkdir()
        source = docs / "README.md"
        source.write_text("# Home", encoding="utf-8")
        (docs / "other.md").write_text("# Heading", encoding="utf-8")
        (root / "data (1).png").touch()
        example = (
            "``example `[code](missing.md)` here`` [outside](//example.com)\n\n"
            "~~~md\n[missing](missing.md)\n~~~\n\n"
            "    [missing](missing.md)\n\n"
        )
        text = (
            '[`detail`](other.md?lang=en#heading "Title") '
            "[![preview](../data%20(1).png)](other.md)\n\n"
            "[more][ref]\n\n[ref]: other.md#heading\n"
        )
        config = MkDocsConfig()
        assert isinstance(config, MkDocsConfig)
        config["docs_dir"] = str(docs)
        config["extra"] = {"revision": "test/ref"}
        file = File(source.name, str(docs), str(root / "site"), False)
        page = Page(None, file, config)

        def render_site(markdown: str) -> str:
            return on_page_markdown(markdown, page, config, Files([file]))

        def render_wiki(markdown: str) -> str:
            return rewrite_links(markdown, source, root, "test/ref")

        attachment = f"{REPOSITORY}/blob/test%2Fref/data%20%281%29.png"
        assert render_site(example + text) == example + text.replace(
            "../data%20(1).png", attachment
        )
        assert render_wiki(example + text) == (
            example
            + f'[`detail`]({WIKI}/other?lang=en#heading "Title") '
            + f"[![preview]({attachment})]({WIKI}/other)\n\n"
            + f"[more][ref]\n\n[ref]: {WIKI}/other#heading\n"
        )
        for invalid in ("missing.md", "../../outside", "%2E%2E/%2E%2E/outside"):
            for render in (render_site, render_wiki):
                with pytest.raises(ValueError, match="README.md: invalid local link") as exc:
                    render(f"[bad]({invalid})")
                assert invalid in str(exc.value)

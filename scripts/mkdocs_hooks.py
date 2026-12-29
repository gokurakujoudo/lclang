"""Connect MkDocs to canonical navigation, repository links and shared assets."""

import subprocess
from pathlib import Path
from typing import cast

from mkdocs.config.defaults import MkDocsConfig
from mkdocs.structure.files import File, Files, InclusionLevel
from mkdocs.structure.pages import Page

from scripts.document_links import repository_url, rewrite_local_links
from scripts.package_version import read_package_version
from scripts.site_navigation import documentation_groups


def on_config(config: MkDocsConfig) -> MkDocsConfig:
    """Derive navigation and version without maintaining a second tutorial inventory."""
    root = Path(config.docs_dir).parent
    output = Path(config.site_dir).resolve()
    if not output.is_relative_to(root / "build") or output == root / "build":
        raise ValueError("Site output must be a subdirectory of the repository build directory")
    config.nav = [
        {name: [page.as_posix() for page in pages]}
        for name, pages in documentation_groups(root).items()
    ]
    config.extra["version"] = read_package_version(root)
    if "revision" not in config.extra:
        config.extra["revision"] = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            text=True,
        ).strip()
    config.edit_uri = f"blob/{config.extra['revision']}/docs/"
    return config


def on_files(files: Files, config: MkDocsConfig) -> Files:
    """Publish shared site assets without copying them into canonical Markdown."""
    site = Path(config.docs_dir).parent / "site"
    for path in sorted(site.rglob("*")):
        if path.is_file() and path.suffix not in {".md", ".html"}:
            files.append(
                File.generated(
                    config,
                    path.relative_to(site).as_posix(),
                    abs_src_path=str(path),
                    inclusion=InclusionLevel.INCLUDED,
                )
            )
    return files


def on_page_markdown(markdown: str, page: Page, config: MkDocsConfig, files: Files) -> str:
    """Keep document links native to MkDocs and point repository links at the built commit."""
    root = Path(config.docs_dir).parent
    source = Path(config.docs_dir) / page.file.src_uri

    def destination(path: Path) -> str | None:
        if path.is_relative_to(root / "docs"):
            return None
        return repository_url(path, root, str(cast(object, config.extra["revision"])))

    return rewrite_local_links(markdown, source, root, destination)

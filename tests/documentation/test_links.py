"""Local Markdown navigation contracts without external-network dependency."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from tests.documentation.examples import ROOT, document_paths
from tests.documentation.navigation import check_markdown_links


def test_local_document_links_resolve() -> None:
    """Published descriptions stand alone and all local references resolve."""
    check_markdown_links([*document_paths(), ROOT / "CHANGELOG.md"], ROOT)


def test_markdown_targets_report_the_source_and_the_broken_link() -> None:
    """A renamed repeated heading and a deleted image each break a different link."""
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        (root / "docs").mkdir()
        source = root / "docs/start.md"
        other = root / "docs/detail.md"
        image = root / "screen shot.png"
        image.touch()
        other.write_text("# More `help`\n\n## More help\n", encoding="utf-8")
        source.write_text(
            "# Start\n\n[Here](#start) [`api`](detail.md#more-help-1)\n"
            "![preview](../screen%20shot.png)\n\n"
            "`[missing](file.md)`\n\n~~~md\n[ignored](file.md)\n~~~\n",
            encoding="utf-8",
        )
        check_markdown_links([source, other], root)
        image.unlink()
        with pytest.raises(AssertionError, match="start.md.*screen%20shot.png"):
            check_markdown_links([source, other], root)
        image.touch()
        other.write_text("# More help\n\n## Renamed\n", encoding="utf-8")
        with pytest.raises(AssertionError, match="start.md.*detail.md#more-help-1"):
            check_markdown_links([source, other], root)

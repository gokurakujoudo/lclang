"""Extract exact marked Markdown source for independent document examples."""

from pathlib import Path

from tests.documentation.markdown_blocks import (
    EXECUTION_MARKER,
    read_marked_blocks,
    strip_file_cases,
)

# Resolve document paths from the repository root, independent of the test working directory.
ROOT = Path(__file__).resolve().parents[2]


def marked_blocks(
    text: str,
    marker: str = EXECUTION_MARKER,
    language: str = "python",
    *,
    filename: str = "Markdown",
) -> list[str]:
    """Collect standalone examples while leaving file-backed examples to their own runner."""
    return read_marked_blocks(strip_file_cases(text), marker, language, filename=filename)


def document_paths() -> list[Path]:
    """Return the single root README and every maintained documentation page."""
    return [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]


def execute_example(source: str, filename: str) -> dict[str, object]:
    """Execute exact source in a fresh namespace and return fixture entry points."""
    namespace: dict[str, object] = {"__name__": "lclang_document_example"}
    exec(compile(source, filename, "exec"), namespace)
    return namespace

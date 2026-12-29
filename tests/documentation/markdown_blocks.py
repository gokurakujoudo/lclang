"""Read marked Markdown fences and check the imports in their Python source."""

import ast
import re

EXECUTION_MARKER = "<!-- lclang-doc-exec -->"
CASE_PATTERN = re.compile(
    r"<!-- lclang-doc-case: ([a-z0-9-]+)(?: exit=([0-9]+))? -->\s*\n(.*?)<!-- /lclang-doc-case -->",
    re.DOTALL,
)


def strip_file_cases(text: str) -> str:
    """Leave blank lines in place of cases to preserve the original Markdown line numbers."""
    return CASE_PATTERN.sub(lambda match: "\n" * match[0].count("\n"), text)


def read_marked_blocks(
    text: str,
    marker: str = EXECUTION_MARKER,
    language: str = "python",
    *,
    filename: str,
    line_offset: int = 0,
) -> list[str]:
    """Read each marked fence verbatim, reporting its original Markdown line on failure."""
    opening = re.compile(r"\s*```" + re.escape(language) + r"[ \t]*\n")
    fence = re.compile(r"^```(.*)$", re.MULTILINE)
    sources: list[str] = []
    for tag in re.finditer(re.escape(marker), text):
        line = line_offset + text.count("\n", 0, tag.start()) + 1
        problem = f"{filename}:{line}: malformed {marker} block, expected a {language} fence"
        start = opening.match(text, tag.end())
        assert start is not None, problem
        end = fence.search(text, start.end())
        assert end is not None and not end[1].strip(), problem
        source = text[start.end() : end.start()]
        assert marker not in source, problem
        sources.append(source)
    return sources


def check_symbol_imports(source: str, label: str) -> None:
    """Identify module imports by document, example or case, and Python line."""
    tree = ast.parse(source, filename=label)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "lclang" or alias.name.startswith("lclang."):
                    raise AssertionError(
                        f"{label}: Python line {alias.lineno}: "
                        f"import explicit symbols from {alias.name}"
                    )

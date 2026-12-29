"""Whitespace preservation and malformed-marker contracts for document fixtures."""

import pytest

from tests.documentation.cases import extract_file_cases
from tests.documentation.examples import execute_example, marked_blocks
from tests.documentation.markdown_blocks import EXECUTION_MARKER, check_symbol_imports


def test_extractor_preserves_all_source_whitespace() -> None:
    """A leading blank line belongs to the example rather than the fence header."""
    source = '\nvalue = "line"\n\nassert value == "line"\n'
    assert marked_blocks(f"{EXECUTION_MARKER}\n```python\n{source}```") == [source]


@pytest.mark.parametrize("suffix", ["", "\n```lcl\n1\n```", "\nprose\n```python\n1\n```"])
def test_extractor_rejects_unpaired_or_misplaced_markers(suffix: str) -> None:
    """Markers cannot silently select the wrong language or a later unrelated block."""
    with pytest.raises(AssertionError, match="malformed"):
        marked_blocks(EXECUTION_MARKER + suffix)


def test_interleaved_examples_belong_to_exactly_one_collector() -> None:
    """File cases stay out of ordinary examples, which run with independent globals."""
    first = "shared = 1\n"
    last = 'assert "shared" not in globals()\n'
    text = (
        f"{EXECUTION_MARKER}\n```python\n{first}```\n"
        "<!-- lclang-doc-case: disk -->\n"
        f"{EXECUTION_MARKER}\n```python\nprint(2)\n```\n"
        "<!-- /lclang-doc-case -->\n"
        f"{EXECUTION_MARKER}\n```python\n{last}```\n"
    )
    ordinary = marked_blocks(text)
    assert ordinary == [first, last]
    (case,) = extract_file_cases(text, "guide.md")
    assert (case.filename, case.name, case.source) == ("guide.md", "disk", "print(2)\n")
    for index, source in enumerate(ordinary, 1):
        execute_example(source, f"guide.md:{index}")


def test_unclosed_ordinary_fence_cannot_consume_a_later_example() -> None:
    """A later closing fence cannot make an earlier broken example appear valid."""
    text = (
        f"title\n{EXECUTION_MARKER}\n```python\nmissing_end = 1\n"
        f"{EXECUTION_MARKER}\n```python\nsecond = 2\n```\n"
    )
    with pytest.raises(AssertionError, match="guide.md:2: malformed"):
        marked_blocks(text, filename="guide.md")


def test_dangling_marker_reports_document_case_and_original_line() -> None:
    """A bad marker inside a file case points to its Markdown line and case name."""
    text = f"title\n<!-- lclang-doc-case: disk -->\n{EXECUTION_MARKER}\n<!-- /lclang-doc-case -->\n"
    with pytest.raises(AssertionError, match="guide.md:disk:3: malformed"):
        extract_file_cases(text, "guide.md")


def test_marker_after_file_case_reports_the_original_line() -> None:
    """Excluding earlier file cases preserves Markdown locations and duplicate case labels."""
    case = (
        "<!-- lclang-doc-case: disk -->\n"
        f"{EXECUTION_MARKER}\n```python\nprint(2)\n```\n"
        "<!-- /lclang-doc-case -->\n"
    )
    with pytest.raises(AssertionError, match="guide.md:7: malformed"):
        marked_blocks(case + EXECUTION_MARKER, filename="guide.md")
    with pytest.raises(AssertionError, match="guide.md:7: duplicate case disk"):
        extract_file_cases(case * 2, "guide.md")


@pytest.mark.parametrize("label", ["guide.md:2", "guide.md:disk"])
@pytest.mark.parametrize("module", ["lclang", "lclang.lang"])
def test_import_diagnostics_name_the_example_and_module(label: str, module: str) -> None:
    """A direct package import in either kind of example reports the exact alias line."""
    check_symbol_imports("import lclang_tools\nfrom lclang.lang import define_frame", label)
    with pytest.raises(AssertionError) as caught:
        check_symbol_imports(f"if True:\n    import os, {module} as api\n", label)
    assert f"{label}: Python line 2:" in str(caught.value)
    assert module in str(caught.value)

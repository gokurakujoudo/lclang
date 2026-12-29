"""Execute the configuration files and expected outputs readers see in Markdown."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from tests.documentation.cases import (
    DocumentCase,
    execute_file_case,
    extract_file_cases,
    normalize_workspace,
)
from tests.documentation.examples import ROOT, document_paths
from tests.documentation.markdown_blocks import check_symbol_imports


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(case, id=f"{path.relative_to(ROOT)}:{case.name}")
        for path in document_paths()
        for case in extract_file_cases(path.read_text(encoding="utf-8"), str(path))
    ],
)
def test_document_file_case(case: DocumentCase) -> None:
    """The exact source and displayed results constitute the executable contract."""
    check_symbol_imports(case.source, f"{case.filename}:{case.name}")
    execute_file_case(case)


def test_only_declared_paths_under_the_resolved_root_are_rewritten() -> None:
    """The child sees a canonical cwd even if its parent used another spelling."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        child = root / "subdir"
        child.mkdir()
        canonical = root.resolve()
        text = f"{canonical / 'main.lclcfg'} {canonical}/extra.lclcfg {child / 'main.lclcfg'}"
        assert normalize_workspace(text, child / "..", {"main.lclcfg"}) == (
            f"main.lclcfg {canonical}/extra.lclcfg {child / 'main.lclcfg'}"
        )

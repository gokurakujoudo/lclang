"""Check versioned source identities before cross-document resolution."""

from pathlib import Path
from typing import cast

import pytest

from lclang.config import ConfigSources, ImportResolution, ImportSite, analyze_config, parse_config
from lclang.config.analysis.import_resolution import iter_imports
from lclang.config.expression_adapter import scan_config_tokens
from lclang.error import ConfigurationErrorCode, LclValidationError
from lclang.lang.common.source_location import SourcePosition

EDITOR_TEXT = (
    'label: "🚉"\r\n'
    '  using? "service.lclcfg"\r\n'
    '\timport f"{resource()}.lclcfg" as tasks.prices\r\n'
)


def test_unresolved_targets_keep_each_keyword_offset_and_parent_chain() -> None:
    """Preserve physical positions even after non-BMP characters, indentation and CRLF."""
    text = EDITOR_TEXT
    doc = parse_config(text, source_name="editor")
    source = scan_config_tokens(text, origin=doc.origin, revision="r2")
    chain = (("root.lclcfg", "r1", 12),)
    (first, using), (second, alias) = iter_imports(doc, source, chain)
    assert first is doc.declarations[1] and second is doc.declarations[2]
    assert isinstance(using, ImportResolution) and isinstance(alias, ImportResolution)
    assert using.site == ImportSite("editor", "r2", text.index("using?"), chain=chain)
    assert alias.site == ImportSite("editor", "r2", text.index("import"), chain=chain)
    assert using.kind == "using" and using.optional and using.alias is None
    assert alias.kind == "import" and not alias.optional and alias.alias == "tasks.prices"
    for item in (using, alias):
        assert item.document_id is None and item.target_path is None
        assert item.status == "unresolved"


def test_each_expansion_reports_only_its_unresolved_target() -> None:
    """Optional absences stay quiet and repeated imports retain distinct parent chains."""
    root = 'import "child.lclcfg" as one\nimport "child.lclcfg" as two'
    sources = ConfigSources()
    sources.define_source("child.lclcfg", EDITOR_TEXT, source_name="editor", revision="r2")
    sources.mark_missing("service.lclcfg")
    result = analyze_config(root, source_path="root.lclcfg", revision="r1", sources=sources)
    assert len(result.imports) == 6
    assert len(result.diagnostics) == 2
    for index, issue in enumerate(result.diagnostics):
        parent, optional, unresolved = result.imports[3 * index : 3 * index + 3]
        assert parent.status == "resolved" and parent.document_id == index + 1
        assert optional.status == "missing" and optional.optional
        assert unresolved.status == "unresolved"
        offset = root.index("import") if index == 0 else root.rindex("import")
        chain = ((str(Path("root.lclcfg").absolute()), "r1", offset),)
        assert optional.site.chain == unresolved.site.chain == chain
        assert optional.site.offset == EDITOR_TEXT.index("using?")
        assert unresolved.site.offset == EDITOR_TEXT.index("import")
        assert issue.document_id == parent.document_id and issue.severity == "information"
        assert issue.code == ConfigurationErrorCode.E42_UNRESOLVED_TARGET
        assert issue.span is not None and issue.span.snapshot is None
        assert issue.span.start == SourcePosition(3, 1, EDITOR_TEXT.index("\timport"))
        assert issue.span.end == SourcePosition(4, 1, len(EDITOR_TEXT))
        assert "resource" not in issue.message and "service" not in issue.message


@pytest.mark.parametrize(
    ("target", "status", "code"),
    [
        ('f"{__file__}"', "cycle", ConfigurationErrorCode.E23_CYCLE),
        ('f"bad.txt"', "invalid", ConfigurationErrorCode.E24_USING_TARGET_MUST_END_IN_LCLCFG),
    ],
)
def test_failed_introductions_report_the_resolved_reason_once(
    target: str, status: str, code: ConfigurationErrorCode
) -> None:
    """A definite failure carries its own code and the full physical declaration span."""
    text = f"# 🚉\r\n  using {target}\r\n"
    result = analyze_config(text, source_path="root.lclcfg", revision="r1")
    (item,) = result.imports
    assert item.status == status and item.site.offset == text.index("using")
    assert item.site.chain == ()
    (issue,) = result.diagnostics
    assert issue.code == code and issue.severity == "error" and issue.document_id == 0
    assert issue.span is not None and issue.span.snapshot is None
    assert issue.span.start == SourcePosition(2, 1, 5)
    assert issue.span.end == SourcePosition(3, 1, len(text))


@pytest.mark.parametrize(
    "path,revision,offset,chain",
    [
        ("", "", 0, ()),
        (object(), "", 0, ()),
        ("root", 1, 0, ()),
        ("root", "", True, ()),
        ("root", "", -1, ()),
        ("root", "", 0, []),
        ("root", "", 0, (("ancestor",),)),
        ("root", "", 0, (("valid", "", 0), ("ancestor", "v", -1))),
        ("root", "", 0, (["ancestor", "v", 0],)),
    ],
)
def test_invalid_import_identity_is_rejected(
    path: object,
    revision: object,
    offset: object,
    chain: object,
) -> None:
    """Reject mutable or malformed keys before mapping any sources."""
    with pytest.raises(LclValidationError) as error:
        ImportSite(
            cast(str, path),
            cast(str, revision),
            cast(int, offset),
            chain=cast(tuple[tuple[str, str, int], ...], chain),
        )
    assert error.value.code == ConfigurationErrorCode.E42_STALE_IMPORT_MAPPING

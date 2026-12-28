"""Check versioned source identities before cross-document resolution."""

from typing import cast

import pytest

from lclang.config import ImportResolution, ImportSite, parse_config
from lclang.config.analysis.import_resolution import collect_imports
from lclang.config.expression_adapter import scan_config_tokens
from lclang.error import ConfigurationErrorCode, LclValidationError


def test_unresolved_targets_keep_each_keyword_offset_and_parent_chain() -> None:
    """Preserve physical positions even after non-BMP characters, indentation and CRLF."""
    text = (
        'label: "🚉"\r\n'
        '  using? "service.lclcfg"\r\n'
        '\timport f"{resource()}.lclcfg" as tasks.prices\r\n'
    )
    doc = parse_config(text, source_name="editor")
    source = scan_config_tokens(text, origin=doc.origin, revision="r2")
    chain = (("root.lclcfg", "r1", 12),)
    imports, issues = collect_imports(doc, source, document_id=4, chain=chain)
    using, alias = imports
    assert isinstance(using, ImportResolution) and isinstance(alias, ImportResolution)
    assert using.site == ImportSite("editor", "r2", text.index("using?"), chain=chain)
    assert alias.site == ImportSite("editor", "r2", text.index("import"), chain=chain)
    assert using.kind == "using" and using.optional and using.alias is None
    assert alias.kind == "import" and not alias.optional and alias.alias == "tasks.prices"
    assert len(issues) == 2
    for issue, item in zip(issues, imports, strict=True):
        assert item.document_id is None and item.target_path is None
        assert item.status == "unresolved"
        assert issue.document_id == 4 and issue.severity == "information"
        assert issue.code == ConfigurationErrorCode.E42_UNRESOLVED_TARGET
        assert issue.span is not None and issue.span.snapshot is None
        assert "resource" not in issue.message and "service" not in issue.message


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

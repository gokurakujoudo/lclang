"""Keep record members attached to the correct declaration and import instance."""

from lclang.config import ConfigSources, analyze_config
from lclang.lang.types import TypeDescriptor, TypeEnvironment, export_type_metadata


def test_forward_alias_preserves_record_access_and_reports_the_member_only() -> None:
    """Order dependencies before following nested aliases through a later declaration."""
    text = "first: start.pos.x\nstart: point\npoint: {pos={x=1}, y=2}\nlast: start.pos.missing"
    result = analyze_config(text)
    (issue,) = result.diagnostics
    assert issue.code == "LCL151321" and issue.span
    assert text[issue.span.start.offset : issue.span.end.offset] == "missing"
    position = result.documents[0].syntax.source.get_position_at
    assert result.get_type_at(position(text.index(".x") + 1)) == TypeDescriptor("named", name="int")
    field = result.find_definition_at(position(text.index(".x") + 1))
    assert field and field.span and field.span.start.offset == text.index("x=1")
    references = result.find_references_of(position(text.index("pos=")))
    assert [r.span.start.offset for r in references] == [text.index("pos."), text.rindex("pos.")]


def test_repeated_imports_keep_record_origins_and_completions_distinct() -> None:
    """Identical source offsets in separate imports belong to different documents."""
    sources = ConfigSources()
    sources.define_source("point.lclcfg", "point: {x=1, y='axis'}")
    text = (
        'import "point.lclcfg" as left\nimport "point.lclcfg" as right\n'
        "first: left.point.x\nsecond: right.point.x\nnext: right.point."
    )
    result = analyze_config(text, source_path="main.lclcfg", sources=sources)
    source = result.documents[0].syntax.source
    for alias, owner in (("left", 1), ("right", 2)):
        use = source.get_position_at(text.index(f"{alias}.point.x") + len(alias) + 7)
        field = result.find_definition_at(use)
        assert field and field.span and field.document_id == owner
        assert field.span.start.offset == len("point: {")
        (reference,) = result.find_references_of(field.span.start, document_id=owner)
        assert reference.document_id == 0 and reference.span.start == use
    suggestions = result.get_completions_at(source.get_position_at(len(text)))
    assert [(s.label, s.type.name if s.type else None) for s in suggestions] == [
        ("x", "int"),
        ("y", "str"),
    ]


def test_record_choice_offers_common_fields_without_a_false_definition() -> None:
    """Combine types in source order but avoid choosing between two field locations."""
    text = 'point: {x=1, y=2} if true else {x="text", z=3}\nvalue: point.x\ndraft: point.'
    result = analyze_config(text)
    position = result.documents[0].syntax.source.get_position_at
    cursor = position(text.index(".x") + 1)
    value = result.get_type_at(cursor)
    assert value and value.kind == "union" and [a.name for a in value.args] == ["int", "str"]
    assert result.find_definition_at(cursor) is None
    (item,) = result.get_completions_at(position(len(text)))
    assert item.label == "x" and item.type == value


def test_same_record_in_both_branches_and_safe_access_preserve_evidence() -> None:
    """A shared declaration remains a single target through a nullable receiver."""
    text = (
        "point: {x=1}\nchoice: point if true else point\n"
        "maybe: choice if true else None\nresult: maybe?.x"
    )
    result = analyze_config(text)
    assert not result.diagnostics
    cursor = result.documents[0].syntax.source.get_position_at(len(text) - 1)
    value = result.get_type_at(cursor)
    assert value and {part.name for part in value.args} == {"int", None}
    field = result.find_definition_at(cursor)
    assert field and field.span and field.span.start.offset == text.index("x=1")


def test_unknown_and_masked_records_do_not_publish_private_fields() -> None:
    """Never infer a shape from only one possible branch or change the host catalog."""
    host = TypeEnvironment()
    host.define_variable("opaque", TypeDescriptor("unknown"))
    snapshot = host.freeze()
    original = export_type_metadata(snapshot)
    for prefix in (
        "secret!: {password=1}\ncopy: secret",
        "copy: {password=1} if true else opaque",
    ):
        text = f"{prefix}\nresult: copy.other\ndraft: copy."
        result = analyze_config(text, environment=snapshot)
        source = result.documents[0].syntax.source
        assert result.get_completions_at(source.get_position_at(len(text))) == ()
        assert not any(d.code == "LCL151321" for d in result.diagnostics)
        if "secret!" in prefix:
            assert all(s.name != "password" for s in result.symbols)
    assert export_type_metadata(snapshot) == original


def test_known_field_with_unknown_value_still_has_a_definition() -> None:
    """Keep the field token navigable even if the host cannot supply its type."""
    host = TypeEnvironment()
    host.define_variable("input", TypeDescriptor("unknown"))
    text = "point: {x=input}\nvalue: point.x"
    result = analyze_config(text, environment=host.freeze())
    cursor = result.documents[0].syntax.source.get_position_at(len(text) - 1)
    value = result.get_type_at(cursor)
    assert value and value.kind == "unknown"
    field = result.find_definition_at(cursor)
    assert field and field.span and field.span.start.offset == text.index("x=")


def test_masked_record_display_keeps_the_missing_field_diagnostic_private() -> None:
    """Preserve a masked diagnostic without adding confidential names to the index."""
    result = analyze_config("secret!: {password=1}.mistyped\nok!: {password=1}.password")
    (issue,) = result.diagnostics
    assert issue.code == "LCL151321" and issue.actual_type is None
    assert "mistyped" not in issue.message
    assert all(symbol.name != "password" for symbol in result.symbols)

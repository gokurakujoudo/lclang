"""Navigate immutable record displays without inventing a host declaration."""

from lclang.lang.analysis import analyze_expression


def test_record_names_use_the_physical_identifier_range() -> None:
    """A definition spans just the field name, even before spaces and a newline."""
    text = "{位置 = {横轴 = 1}, label='a'}.位置.横轴"
    result = analyze_expression(text)
    assert not result.diagnostics
    position = result.documents[0].syntax.source.get_position_at
    for name in ("位置", "横轴"):
        use = position(text.rindex(name))
        field = result.find_definition_at(use)
        assert field and field.span and field.document_id == 0
        assert field.span.start == position(text.index(name))
        assert field.span.end == position(text.index(name) + len(name))
        assert field.span.snapshot is None
        (reference,) = result.find_references_of(field.span.start)
        assert reference.span.start == use and reference.symbol_id == field.symbol_id
        assert result.find_definition_at(field.span.end) is None
    assert result.expression_types[0].type.name == "int"


def test_direct_display_completes_a_partial_field_name() -> None:
    """Restrict the suggestions to fields of the receiver matching the prefix."""
    result = analyze_expression("{name='test', count=1}.na")
    cursor = result.documents[0].syntax.document.span.end
    (name,) = result.get_completions_at(cursor)
    assert name.insert_text == name.label == "name"
    assert name.type and name.type.name == "str"
    assert name.replacement_span.start.offset == cursor.offset - 2

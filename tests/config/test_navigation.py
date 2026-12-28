"""Exercise public navigation on immutable revision snapshots."""

import pytest

from lclang.config import analyze_config
from lclang.error import LclValidationError
from lclang.lang import SourcePosition
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeBinding, TypeDescriptor, TypeEnvironment


def test_binding_history_local_arguments_and_revisions() -> None:
    """Follow the winning global definition without capturing a local parameter."""
    text = "x: 1\r\nf: x -> x\r\ny: f(x)\r\nx: 2"
    old = analyze_config(text, revision="a")
    position = old.documents[0].syntax.source.get_position_at
    first = old.find_definition_at(position(0))
    assert first and first.span and first.span.start == position(0)
    assert not old.find_references_of(position(0))
    local = old.find_definition_at(position(text.index("x ->")))
    assert local and local.kind == "parameter" and local.span
    assert old.find_definition_at(position(text.index("-> x") + 3)) is local
    (local_ref,) = old.find_references_of(local.span.start)
    assert local_ref.span.start == position(text.index("-> x") + 3)
    caller = position(text.index("(x)") + 1)
    last = old.find_definition_at(caller)
    assert last and last.span and last.span.start == position(text.rindex("x:"))
    assert old.find_definition_at(last.span.start) is last
    newer = analyze_config(text.split("\r\nx: 2")[0], revision="b")
    assert newer.find_definition_at(caller) == first
    assert old.find_definition_at(caller) is last
    assert old.documents[0].syntax.revision == "a"
    assert newer.documents[0].syntax.revision == "b"
    assert old.find_definition_at(position(len(text))) is None
    assert old.find_references_of(position(1)) == ()


def test_standard_and_host_declarations_do_not_require_physical_files() -> None:
    """Look up declarations from the type snapshot without a runtime value."""
    env = TypeEnvironment()
    env.define_variable("label", str, description="Display text")
    result = analyze_expression("len(label) + len(label)", environment=env.freeze())
    position = result.documents[0].syntax.source.get_position_at
    length = result.find_definition_at(position(1))
    assert length and length.name == "len" and length.document_id is None
    host = result.find_definition_at(position(5))
    assert host and host.span is None and host.description == "Display text"
    assert host.type.name == "str"
    assert [r.span.start.offset for r in result.find_references_of(position(5))] == [4, 17]
    assert [r.span.start.offset for r in result.find_references_of(position(1))] == [0, 13]
    for method in (result.find_references_of, result.find_definition_at):
        with pytest.raises(LclValidationError):
            method(position(0), document_id=1)
        with pytest.raises(LclValidationError):
            method(SourcePosition(1, 1, 2))


def test_repeated_queries_in_a_large_document_and_deep_forward_chain() -> None:
    """Resolve thousands of declarations and reuse the stored reference groups."""
    count = 1100
    forward = "".join(f"node{i}: node{i+1}\n" for i in range(count))
    uses = "".join(f"tasks.t{i}.priority: node0\n" for i in range(count))
    text = f"{forward}node{count}: 1\n{uses}"
    result = analyze_config(text)
    assert not result.diagnostics
    position = result.documents[0].syntax.source.get_position_at
    selected = position(text.rindex("node0"))
    binding = result.find_definition_at(selected)
    assert binding and binding.type.name == "int" and binding.span
    refs = result.find_references_of(binding.span.start)
    assert len(refs) == count
    assert refs[-1].span.start == selected
    for ref in refs[::20]:
        assert result.find_references_of(ref.span.start) is refs
        assert result.find_definition_at(ref.span.start) is binding


def test_masked_configuration_navigation_retains_only_detached_locations() -> None:
    """Navigate names without retaining the document text in reference spans."""
    text = "password!: 'do-not-copy'\ncopy: password"
    result = analyze_config(text)
    position = result.documents[0].syntax.source.get_position_at
    target = result.find_definition_at(position(text.rindex("password")))
    assert target and target.span and target.span.snapshot is None
    (reference,) = result.find_references_of(position(0))
    assert reference.span.snapshot is None
    assert "do-not-copy" not in repr((target, reference))


def test_masked_host_metadata_is_private_even_through_an_alias() -> None:
    """Preserve the binding identity without copying private types or descriptions."""
    host = TypeEnvironment()
    host.define_binding(
        TypeBinding(
            "secret",
            TypeDescriptor("literal", literals=("private-token",)),
            description="private-help",
            masked=True,
        )
    )
    text = "alias: secret\ncopy: alias\nlocal: (secret -> secret)(1)"
    result = analyze_config(text, environment=host.freeze())
    position = result.documents[0].syntax.source.get_position_at
    hidden = result.find_definition_at(position(text.index("secret")))
    assert hidden and hidden.name == "secret" and hidden.type.kind == "unknown"
    assert not hidden.description
    assert len(result.find_references_of(position(text.index("secret")))) == 1
    local = result.find_definition_at(position(text.rindex("secret")))
    assert local and local.symbol_id != hidden.symbol_id and local.kind == "parameter"
    assert local.type.name == "int" and not result.diagnostics
    assert "private-" not in repr((result.symbols, result.expression_types, result.diagnostics))

"""Exercise single-document indexing with unresolved directives and host catalogs."""

from lclang.config import parse_config
from lclang.config.analysis.declaration_index import DeclarationIndex, index_config
from lclang.config.expression_adapter import scan_config_tokens
from lclang.error import DataModelErrorCode
from lclang.lang.ast import LclFunction
from lclang.lang.stdlib import get_standard_types
from lclang.lang.types import TypeBinding, TypeDescriptor, TypeEnvironment


def collect(text: str, *host_names: str) -> DeclarationIndex:
    """Parse one document with optional host declarations."""
    doc = parse_config(text)
    env = TypeEnvironment()
    for name in host_names:
        env.define_variable(name, TypeDescriptor("named", name="int"))
    return index_config(
        doc, source=scan_config_tokens(text, origin=doc.origin), environment=env.freeze()
    )


def test_later_definitions_resolve_forward_references_without_losing_source_order() -> None:
    """Keep both sites and the original privacy marker across a redefinition."""
    text = (
        'using "base.lclcfg"\r\n'
        'summary: f"🚉 {tasks.nav.code}"\r\n'
        "tasks.nav.code!: deprecated\r\n"
        'import "extra.lclcfg" as extra\r\n'
        "tasks.nav.code: next_code\r\n"
        "next_code: 301\r\n"
    )
    result = collect(text)
    summary, previous, current, code = result.declarations
    assert [site.ordinal for site in result.declarations] == [1, 2, 4, 5]
    assert previous.symbol.symbol_id != current.symbol.symbol_id
    assert result.effective["tasks.nav.code"] is current
    assert result.masked_names == frozenset({"tasks.nav.code"})
    assert summary.symbol.name == "summary"
    assert result.scope.diagnostics == ()
    assert [r.name for r in result.scope.references] == [
        "tasks",
        "tasks.nav",
        "tasks.nav.code",
        "deprecated",
        "next_code",
    ]
    assert result.scope.references[2].symbol_id == current.symbol.symbol_id
    assert result.scope.resolve_node(previous.expression) is None
    assert result.scope.resolve_node(current.expression) is code.symbol
    assert result.scope.bindings["tasks.nav"].kind == "proxy"
    assert result.scope.bindings["tasks"].span is None
    assert previous.symbol.span is not None
    span = previous.symbol.span
    assert span.snapshot is None and text[span.start.offset : span.end.offset] == "tasks.nav.code"
    assert [text[s.start.offset : s.end.offset] for s in current.name_spans] == [
        "tasks",
        "nav",
        "code",
    ]
    assert [s.start.line for s in current.name_spans] == [5, 5, 5]
    assert result.scope.references[2].span.start.offset == text.index("code")


def test_repeated_introductions_keep_distinct_instances_and_revisions() -> None:
    """Retain each introduction site even when the same syntax tree is reused."""
    parent = parse_config('using "shared.lclcfg"\nusing "shared.lclcfg"')
    text = "call: (x) -> x"
    doc = parse_config(text)
    first, second = [
        index_config(
            doc,
            source=scan_config_tokens(text, origin=doc.origin, revision="r1"),
            document_id=ordinal,
            parent_id=0,
            introduction_span=directive.span,
        )
        for ordinal, directive in enumerate(parent.declarations, 1)
    ]
    assert first.scope.document.introduction_span != second.scope.document.introduction_span
    assert first.scope.document.revision == second.scope.document.revision == "r1"
    assert first.scope.references[0].document_id == 1
    assert second.scope.references[0].document_id == 2
    assert first.effective["call"].symbol != second.effective["call"].symbol


def test_multiline_paths_local_shadowing_and_recursive_function() -> None:
    """Resolve body and default names separately on their original physical lines."""
    text = (
        "tasks.nav.run: (tasks=tasks.nav.id) -> (\r\n"
        "  tasks.name,  # parameter\r\n"
        "  recur(tasks)\r\n"
        ")\r\n"
        "tasks.nav.id: 7\r\n"
        "recur: (arg) -> recur(arg)\r\n"
        "lookup: tasks.  # prefix\r\n"
        "    nav.run\r\n"
    )
    result = collect(text)
    run, task_id, recur, lookup = result.declarations
    assert run.symbol.kind == "function" and isinstance(run.expression, LclFunction)
    parameter = result.scope.resolve_node(run.expression.parameters[0])
    assert parameter is not None
    assert result.scope.references[2].symbol_id == task_id.symbol.symbol_id
    assert result.scope.references[3].symbol_id == parameter.symbol_id
    assert result.scope.references[4].kind == "member"
    assert [r.symbol_id for r in result.scope.references if r.name == "recur"] == [
        recur.symbol.symbol_id,
        recur.symbol.symbol_id,
    ]
    assert result.scope.resolve_node(lookup.expression) is run.symbol
    final = result.scope.references[-1]
    assert final.span.start.line == 8 and final.span.start.column == 9
    assert final.span.start.offset == text.rindex("run")


def test_reservations_replace_prior_definitions_and_limit_host_fallback() -> None:
    """Honor each marker after selecting the last definition for its path."""
    result = collect(
        "x!: 1\nx: RUNTIME_OVERRIDE\ny: NEED_OVERRIDE\npending: RUNTIME_OVERRIDE\n"
        "a: 2\na: FRAME_PROXY\na.b: 3\nvalues: (x,y,pending,a.b)",
        "x",
        "y",
    )
    selected = result.scope.bindings
    assert result.masked_names == {"x"}
    assert result.effective["x"].symbol.kind == "runtime" and selected["x"].document_id is None
    assert selected["y"] is result.effective["y"].symbol
    assert selected["pending"].kind == "runtime"
    assert selected["a"] is result.effective["a"].symbol
    assert result.scope.references[-1].symbol_id == selected["a.b"].symbol_id
    assert result.scope.diagnostics == ()


def test_prefix_conflict_uses_real_declaration_locations_and_hides_values() -> None:
    """Report both conflicting declarations without retaining sensitive text."""
    text = 'dep!: "sensitive"\ndep.task: 1'
    result = collect(text)
    (diagnostic,) = result.scope.diagnostics
    assert diagnostic.code == DataModelErrorCode.E41_SCOPED_BINDING_PREFIX_CONFLICT
    assert diagnostic.severity == "error" and diagnostic.document_id == 0
    assert diagnostic.span == result.effective["dep.task"].symbol.span
    assert diagnostic.related_locations[0].span == result.effective["dep"].symbol.span
    assert diagnostic.related_locations[0].document_id == 0
    assert "sensitive" not in repr(diagnostic)


def test_a_real_binding_in_either_catalog_or_document_can_block_a_path() -> None:
    """Point to the local declaration when only one side has a source location."""
    for text, name in [("dep.task: 1", "dep"), ("dep: 1", "dep.task")]:
        result = collect(text, name)
        (conflict,) = result.scope.diagnostics
        assert conflict.code == DataModelErrorCode.E41_SCOPED_BINDING_PREFIX_CONFLICT
        assert conflict.span == result.declarations[0].symbol.span
        assert not conflict.related_locations


def test_host_and_document_override_the_standard_catalog_without_reading_environment() -> None:
    """Select explicit environment paths and retain utility methods and fallback members."""
    text = (
        "env.PORT: 42\nenv.get: 3\nname: 4\n"
        "values: (env.PORT, env.USER, env.get, env.field_names, len, name, abs)\n"
        "abs: 7"
    )
    doc = parse_config(text)
    env = TypeEnvironment()
    env.define_binding(TypeBinding("name", TypeDescriptor("named", name="str"), masked=True))
    env.define_variable("len", TypeDescriptor("named", name="str"))
    result = index_config(
        doc,
        source=scan_config_tokens(text, origin=doc.origin),
        environment=env.freeze(),
        standard_types=get_standard_types(),
    )
    assert result.scope.diagnostics == () and result.masked_names == {"name"}
    assert result.scope.bindings["name"] is result.effective["name"].symbol
    assert result.scope.bindings["len"].type.name == "str"
    assert result.scope.bindings["abs"] is result.effective["abs"].symbol
    assert [r.name for r in result.scope.references if r.kind == "member"] == [
        "USER",
        "get",
        "field_names",
    ]
    assert result.scope.references[1].symbol_id == result.effective["env.PORT"].symbol.symbol_id

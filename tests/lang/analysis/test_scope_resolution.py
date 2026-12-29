"""Check how syntax nodes, source positions and lexical binding identities agree."""

import pytest

from lclang.lang import parse_expression, parse_expression_tolerant
from lclang.lang.analysis.expression_analysis import resolve_expression_scope
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.ast import LclFunction, LclListComprehension, LclTry, LclWith
from lclang.lang.engine.lexer.source_tokens import scan_source_tokens
from lclang.lang.types import TypeBinding, TypeDescriptor, TypeEnvironment


def resolve(text: str, *names: str) -> SymbolIndex:
    """Index the input with optional host names and no runtime values."""
    environment = TypeEnvironment()
    for name in names:
        environment.define_variable(name, TypeDescriptor("named", name="str"))
    scope, _ = resolve_expression_scope(parse_expression_tolerant(text), environment.freeze(), None)
    return scope


def visible(index: SymbolIndex, reference: int) -> dict[str, Symbol]:
    """Collect visible names at the start of one indexed reference."""
    return {
        symbol.name: symbol
        for symbol in index.get_visible_symbols_at(index.references[reference].span.start)
    }


def test_nested_defaults_see_only_the_enclosing_function_and_globals() -> None:
    """Check nested shadowing and precise parameter ranges after stars."""
    text = "(x=x, *args, y=x, **kw) -> ((x=x, z=x) -> (x,y,args,kw,z))"
    index = resolve(text, "x")
    outer = index.roots[0]
    assert isinstance(outer, LclFunction)
    inner = outer.body
    assert isinstance(inner, LclFunction)
    host, x, args, y, kw, nested, z = index.symbols
    assert [r.symbol_id for r in index.references] == [
        host.symbol_id,
        host.symbol_id,
        x.symbol_id,
        x.symbol_id,
        nested.symbol_id,
        y.symbol_id,
        args.symbol_id,
        kw.symbol_id,
        z.symbol_id,
    ]
    assert visible(index, 1) == {"x": host}
    assert visible(index, 3) == {"x": x, "args": args, "y": y, "kw": kw}
    assert visible(index, 4) == {"x": nested, "args": args, "y": y, "kw": kw, "z": z}
    assert index.resolve_node(outer.parameters[0]) is x
    assert index.resolve_node(inner.parameters[0]) is nested
    for symbol in index.symbols[1:]:
        assert symbol.span is not None and symbol.span.snapshot is None
        assert text[symbol.span.start.offset : symbol.span.end.offset] == symbol.name


def test_multiple_comprehension_targets_are_visible_in_the_head_and_later_clauses() -> None:
    """Keep the iterable outside its own target's scope."""
    index = resolve("[(x,y) for x in x if x for y in more(x) if y]", "x")
    root = index.roots[0]
    assert isinstance(root, LclListComprehension)
    host, x, y = index.symbols
    assert index.resolve_node(root.clauses[0].target) is x
    assert index.get_reference(root.clauses[1].target) is None
    assert [r.name for r in index.references] == ["x", "y", "x", "x", "more", "x", "y"]
    assert [r.symbol_id for r in index.references] == [
        x.symbol_id,
        y.symbol_id,
        host.symbol_id,
        x.symbol_id,
        None,
        x.symbol_id,
        y.symbol_id,
    ]
    assert visible(index, 0) == visible(index, -1) == {"x": x, "y": y}
    assert visible(index, 2) == {"x": host}
    assert visible(index, 3) == visible(index, 5) == {"x": x}


@pytest.mark.parametrize(
    "text", ["{key:key for key in keys}", "{key for key in keys}", "(key for key in keys)"]
)
def test_other_comprehensions_resolve_every_head_use_to_their_target(text: str) -> None:
    """Cover both dictionary entries and single-element result forms."""
    index = resolve(text)
    (target,) = index.symbols
    assert [(r.name, r.symbol_id) for r in index.references[:-1]] == [
        ("key", target.symbol_id)
    ] * text.count("key", 0, text.index(" for"))
    assert index.references[-1].symbol_id is None
    assert not visible(index, -1)


def test_context_targets_enter_scope_in_order_and_end_after_the_body() -> None:
    """Let each manager use earlier bindings and restore the outer name on exit."""
    index = resolve("(with obj as obj, obj.item as item, guard: (obj,item)), obj", "obj")
    host, obj, item = index.symbols
    manager = index.roots[0].children()[0]
    assert isinstance(manager, LclWith)
    assert index.resolve_node(manager.items[0]) is obj
    assert index.resolve_node(manager.items[1]) is item
    assert index.resolve_node(manager.items[2]) is None
    assert visible(index, 0) == visible(index, -1) == {"obj": host}
    assert visible(index, 1) == {"obj": obj}
    assert visible(index, 3) == {"obj": obj, "item": item}
    assert [r.symbol_id for r in index.references] == [
        host.symbol_id,
        obj.symbol_id,
        None,
        None,
        obj.symbol_id,
        item.symbol_id,
        host.symbol_id,
    ]


def test_exception_alias_is_local_to_one_handler_body() -> None:
    """Exclude the matcher, sibling handlers and finalizer from an alias's scope."""
    text = "try: e except Error(e) as e: use(e) except Other: e except: e finally: e"
    index = resolve(text, "e")
    host, caught = index.symbols
    root = index.roots[0]
    assert isinstance(root, LclTry)
    assert index.resolve_node(root.handlers[0]) is caught
    assert [r.symbol_id for r in index.references if r.name == "e"] == [
        host.symbol_id,
        host.symbol_id,
        caught.symbol_id,
        host.symbol_id,
        host.symbol_id,
        host.symbol_id,
    ]
    assert visible(index, 2) == visible(index, -1) == {"e": host}
    assert visible(index, 3) == {"e": caught}
    assert caught.span is not None and caught.span.start.offset == text.index("as e") + 3


def test_reference_identity_is_specific_to_the_tree_and_document_instance() -> None:
    """Keep structurally equal names from unrelated parses separate."""
    text = "((name))"
    node = parse_expression(text)
    source = scan_source_tokens(text, origin=node.span.origin, revision="v1")
    catalog = TypeEnvironment()
    catalog.define_binding(
        TypeBinding(
            "name", TypeDescriptor("named", name="int"), description="Count", span=node.span
        )
    )
    resolver = ScopeResolver(source, 7, catalog.freeze(), None, 2, node.span)
    resolver.select_bindings({})
    resolver.visit(node, {})
    scope = resolver.freeze((node,))
    (symbol,) = scope.symbols
    assert scope.document.revision == "v1" and scope.document.parent_id == 2
    assert (
        scope.document.introduction_span is not None
        and scope.document.introduction_span.snapshot is None
    )
    assert scope.get_reference(node) is scope.references[0]
    assert scope.references[0].document_id == 7
    assert scope.references[0].span.start.offset == 2
    assert scope.resolve_node(node) is symbol
    assert symbol.document_id is None and symbol.description == "Count"
    assert symbol.span is not None and symbol.span.snapshot is None
    other = parse_expression(text)
    assert (
        node == other and scope.get_reference(other) is None and scope.resolve_node(other) is None
    )
    new, _ = resolve_expression_scope(parse_expression_tolerant(text, revision="v2"), None, None)
    assert new.document != scope.document and new.references[0].symbol_id is None


def test_formatted_values_and_specifiers_have_exact_ranges_without_keyword_labels() -> None:
    """Locate identifiers inside replacement fields and nested format specifications."""
    text = 'f"🚉 {(prices).require(required=TaskState.SUCCESS)!r:{width}}"'
    scope = resolve(text, "prices", "TaskState", "width")
    assert [r.name for r in scope.references] == [
        "prices",
        "require",
        "TaskState",
        "SUCCESS",
        "width",
    ]
    assert [r.kind for r in scope.references] == ["name", "member", "name", "member", "name"]
    for ref in scope.references:
        assert ref.span.snapshot is None
        assert text[ref.span.start.offset : ref.span.end.offset] == ref.name


def test_real_members_and_typed_path_bindings_resolve_differently() -> None:
    """Follow qualified paths until a concrete value or local variable takes over."""
    text = '(dep.task, dep?.task, dep["task"], dep.task.name, dep.missing)'
    obj = resolve(text, "dep")
    assert [(r.kind, r.name) for r in obj.references if r.name != "dep"] == [
        ("member", "task"),
        ("member", "task"),
        ("member", "task"),
        ("member", "name"),
        ("member", "missing"),
    ]
    path = resolve(text, "dep.task")
    leaf = path.bindings["dep.task"]
    assert path.bindings["dep"].kind == "proxy"
    assert visible(path, 0) == {"dep": path.bindings["dep"]}
    assert [(r.kind, r.name, r.symbol_id) for r in path.references if r.name != "dep"] == [
        *([("path", "dep.task", leaf.symbol_id)] * 4),
        ("member", "name", None),
        ("path", "dep.missing", None),
    ]
    assert path.resolve_node(path.roots[0].children()[2]) is leaf
    shadow = resolve("(dep) -> dep.task", "dep.task")
    assert shadow.references[0].symbol_id == shadow.symbols[-1].symbol_id
    assert shadow.references[1].kind == "member"


def test_only_literal_public_string_subscripts_on_known_proxies_form_paths() -> None:
    """Leave computed and private indices to later type checks."""
    scope = resolve('(unknown["x"], p[key], p[1], p["_hidden"], p["x"])', "p.x", "p._hidden")
    assert [(r.name, r.kind) for r in scope.references] == [
        ("unknown", "name"),
        ("p", "name"),
        ("key", "name"),
        ("p", "name"),
        ("p", "name"),
        ("p", "name"),
        ("p.x", "path"),
    ]

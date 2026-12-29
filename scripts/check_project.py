"""Check lclang source-size and exhaustive documentation policies."""

from __future__ import annotations

import ast
import builtins
import inspect
import io
import re
import sys
import tokenize
from collections import deque
from collections.abc import Iterator
from pathlib import Path

from scripts import check_errors

# Maximum code-bearing physical lines per production module.
MAX_SOURCE_LINES = 200
# Python and dataclass protocol methods supported by production objects.
PROTOCOL_METHODS = frozenset(
    name
    for value in (object, type, int, str, list, dict)
    for name in dir(value)
    if name.startswith("__")
    and name.endswith("__")
    and inspect.isroutine(getattr(value, name, None))
) | {
    "__post_init__",
    "__del__",
    "__fspath__",
    "__get__",
    "__set__",
    "__delete__",
    "__set_name__",
    "__length_hint__",
    "__missing__",
    "__complex__",
    "__matmul__",
    "__rmatmul__",
    "__imatmul__",
    "__iadd__",
    "__isub__",
    "__imul__",
    "__itruediv__",
    "__ifloordiv__",
    "__imod__",
    "__ipow__",
    "__ilshift__",
    "__irshift__",
    "__iand__",
    "__ixor__",
    "__ior__",
    "__copy__",
    "__deepcopy__",
    "__setstate__",
    "__buffer__",
    "__release_buffer__",
    "__getattr__",
    "__enter__",
    "__exit__",
    "__aenter__",
    "__aexit__",
    "__await__",
    "__aiter__",
    "__anext__",
    "__iter__",
    "__next__",
}
# Repository root containing the production package.
ROOT = Path(__file__).resolve().parents[1]
DocumentedNode = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
CallableNode = ast.FunctionDef | ast.AsyncFunctionDef


def documented_nodes(nodes: tuple[ast.AST, ...]) -> list[DocumentedNode]:
    """Select declarations in traversal order for constant and documentation checks."""
    return [
        node
        for node in nodes
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def callable_parameters(node: CallableNode, *, method: bool) -> list[str]:
    """Return declared non-receiver parameter names."""
    positional = [*node.args.posonlyargs, *node.args.args]
    if (
        method
        and positional
        and positional[0].arg in {"self", "cls"}
        and not any(
            isinstance(decorator, ast.Name) and decorator.id == "staticmethod"
            for decorator in node.decorator_list
        )
    ):
        positional.pop(0)
    names = [argument.arg for argument in [*positional, *node.args.kwonlyargs]]
    if node.args.vararg is not None:
        names.append(node.args.vararg.arg)
    if node.args.kwarg is not None:
        names.append(node.args.kwarg.arg)
    return names


def exception_names(expression: ast.expr | None) -> set[str]:
    """Read directly named exception types from a handler or raise expression."""
    if expression is None:
        return {"BaseException"}
    if isinstance(expression, ast.Call):
        expression = expression.func
    if isinstance(expression, ast.Tuple):
        return set[str]().union(*(exception_names(item) for item in expression.elts))
    if isinstance(expression, ast.Name):
        return {expression.id} if expression.id[:1].isupper() else set()
    if isinstance(expression, ast.Attribute):
        return {expression.attr} if expression.attr[:1].isupper() else set()
    return set()


def catches_exception(name: str, handlers: set[str]) -> bool:
    """Match explicit names and known builtin exception inheritance."""
    if name in handlers or "BaseException" in handlers:
        return True
    exception = getattr(builtins, name, None)
    return isinstance(exception, type) and any(
        isinstance(handler := getattr(builtins, caught, None), type)
        and issubclass(exception, handler)
        for caught in handlers
    )


def raised_exception_names(node: CallableNode) -> set[str]:
    """Collect direct escaping raises without attributing nested callables."""

    def visit(current: ast.AST, caught: set[str]) -> set[str]:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return set()
        if isinstance(current, ast.Raise):
            return (
                set()
                if current.exc is None
                else {
                    name
                    for name in exception_names(current.exc)
                    if not catches_exception(name, caught)
                }
            )
        if isinstance(current, (ast.Try, ast.TryStar)):
            handled = set[str]().union(*(exception_names(item.type) for item in current.handlers))
            protected = set[str]().union(
                *(visit(child, caught | handled) for child in current.body)
            )
            remaining = [*current.handlers, *current.orelse, *current.finalbody]
            return protected | set[str]().union(*(visit(child, caught) for child in remaining))
        return set[str]().union(*(visit(child, caught) for child in ast.iter_child_nodes(current)))

    return set[str]().union(*(visit(child, set()) for child in node.body))


def class_contract(node: ast.ClassDef) -> tuple[list[str], set[str] | None]:
    """Identify declared fields and the arguments a local constructor accepts."""
    constructor = next(
        (
            member
            for member in node.body
            if isinstance(member, ast.FunctionDef) and member.name in {"__init__", "__new__"}
        ),
        None,
    )
    parameters = set(callable_parameters(constructor, method=True)) if constructor else set[str]()
    required: list[str] = []
    for member in node.body:
        if not isinstance(member, ast.AnnAssign) or not isinstance(member.target, ast.Name):
            continue
        name = member.target.id
        if constructor is None and not is_computed_field(member.value):
            parameters.add(name)
        if not name.startswith("_"):
            kind = "param" if name in parameters else "ivar"
            required.append(f":{kind} {name}:")
    # A subclass can accept arguments from an inherited initializer or dataclass.
    if node.bases and constructor is None:
        return required, None
    return required, parameters


def is_computed_field(value: ast.expr | None) -> bool:
    """Recognize dataclass fields excluded from the generated initializer."""
    if not isinstance(value, ast.Call):
        return False
    function = value.func
    if not (
        isinstance(function, ast.Name)
        and function.id == "field"
        or isinstance(function, ast.Attribute)
        and function.attr == "field"
    ):
        return False
    return any(
        keyword.arg == "init"
        and isinstance(keyword.value, ast.Constant)
        and keyword.value.value is False
        for keyword in value.keywords
    )


def requires_return_field(node: CallableNode) -> bool:
    """Return whether a callable produces a documented result value.

    :param node: Function declaration being checked.
    :returns: ``True`` when its annotation or return statements yield a value.

    .. note::
       Explicit ``-> None`` and bare-return procedures omit ``:returns:``.
    """
    if isinstance(node.returns, ast.Constant) and node.returns.value is None:
        return False
    if node.returns is not None:
        return True
    return any(
        isinstance(child, ast.Return) and child.value is not None for child in ast.walk(node)
    )


def effective_source_lines(source: str, tree: ast.Module) -> int:
    """Count code-bearing physical lines after removing imports and documentation.

    :param source: Complete Python source text.
    :param tree: Parsed syntax tree for the source.
    :returns: Number of nonempty physical implementation lines.
    """
    nodes = tuple(ast.walk(tree))
    return scan_source_lines(source, nodes, documented_nodes(nodes))[0]


def scan_source_lines(
    source: str, nodes: tuple[ast.AST, ...], declarations: list[DocumentedNode]
) -> tuple[int, set[int]]:
    """Count implementation lines and locate inline comments in a single token pass."""
    lines = source.splitlines()
    excluded: list[tuple[tuple[int, int], tuple[int, int]]] = []
    documentation: set[int] = set()
    for scope in declarations:
        for index, statement in enumerate(scope.body):
            if not (
                isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Constant)
                and isinstance(statement.value.value, str)
            ):
                continue
            previous = scope.body[index - 1] if index else None
            attribute_doc = isinstance(scope, (ast.Module, ast.ClassDef)) and isinstance(
                previous, (ast.Assign, ast.AnnAssign)
            )
            if index == 0 or attribute_doc or id(previous) in documentation:
                documentation.add(id(statement))
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)) or (
            isinstance(node, ast.Expr) and id(node) in documentation
        ):
            end_line = node.end_lineno or node.lineno
            start_column = len(lines[node.lineno - 1].encode()[: node.col_offset].decode())
            end_column = len(lines[end_line - 1].encode()[: node.end_col_offset].decode())
            excluded.append(((node.lineno, start_column), (end_line, end_column)))
    ignored = {
        tokenize.ENCODING,
        tokenize.ENDMARKER,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.NEWLINE,
        tokenize.NL,
        tokenize.COMMENT,
    }
    counted: set[int] = set()
    comments: set[int] = set()
    # Import statements and docstrings have disjoint spans. Tokens arrive in source order.
    spans = deque(sorted(excluded))
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            comments.add(token.start[0])
        if token.type in ignored or token.string == ";":
            continue
        while spans and spans[0][1] <= token.start:
            spans.popleft()
        if spans and spans[0][0] <= token.start and token.end <= spans[0][1]:
            continue
        counted.update(
            number
            for number in range(token.start[0], token.end[0] + 1)
            if lines[number - 1].strip()
        )
    return len(counted), comments


def constant_failures(
    source: str, declarations: list[DocumentedNode], comment_lines: set[int], path: Path
) -> Iterator[str]:
    """Require associated explanations for named constants and enum groups."""
    lines = source.splitlines()
    for scope in declarations:
        enum_group = isinstance(scope, ast.ClassDef) and any(
            (
                isinstance(base, ast.Name)
                and base.id in {"Enum", "StrEnum", "IntEnum", "Flag", "IntFlag"}
            )
            or (
                isinstance(base, ast.Attribute)
                and base.attr in {"Enum", "StrEnum", "IntEnum", "Flag", "IntFlag"}
            )
            for base in scope.bases
        )
        group_documented = False
        if isinstance(scope, ast.ClassDef) and scope.lineno > 1:
            group_documented = lines[scope.lineno - 2].lstrip().startswith("#")
        for index, statement in enumerate(scope.body):
            preceding = lines[statement.lineno - 2].strip() if statement.lineno > 1 else ""
            if preceding.startswith("#"):
                group_documented = True
            elif not preceding:
                group_documented = False
            targets = (
                statement.targets
                if isinstance(statement, ast.Assign)
                else [statement.target] if isinstance(statement, ast.AnnAssign) else []
            )
            names = [
                target.id
                for target in targets
                if isinstance(target, ast.Name)
                and (target.id.isupper() or target.id == "__all__" or enum_group)
            ]
            following = scope.body[index + 1] if index + 1 < len(scope.body) else None
            description = (
                isinstance(following, ast.Expr)
                and isinstance(following.value, ast.Constant)
                and isinstance(following.value.value, str)
            )
            inline = (statement.end_lineno or statement.lineno) in comment_lines
            if names and not (group_documented or description or inline):
                yield f"{path}:{statement.lineno}: constant {', '.join(names)} lacks explanation"


def rst_failures(node: DocumentedNode, path: Path, *, method: bool) -> list[str]:
    """Check top-level rST fields, including their indented continuation lines."""
    if isinstance(node, ast.Module):
        return []
    if isinstance(node, ast.ClassDef):
        required, allowed = class_contract(node)
    else:
        parameters = callable_parameters(node, method=method)
        allowed = set(parameters)
        required = [f":param {name}:" for name in parameters]
        if requires_return_field(node):
            required.append(":returns:")
        required.extend(f":raises {name}:" for name in sorted(raised_exception_names(node)))

    location = f"{path}:{node.name}: docstring"
    failures: list[str] = []
    fields: dict[str, set[str]] = {}
    for match in re.finditer(
        r"^:(param|ivar|raises|returns)(?: +([^:\n]+))?:(.*(?:\n[ \t]+.*)*)",
        ast.get_docstring(node) or "",
        re.MULTILINE,
    ):
        kind, name, body = match.groups()
        marker = f":{kind} {name}:" if name else f":{kind}:"
        description = " ".join(body.split())
        if not description:
            failures.append(f"{location} empty '{marker}'")
        if kind == "param" and (
            (allowed is not None and name not in allowed) or f":ivar {name}:" in required
        ):
            failures.append(f"{location} unknown '{marker}'")
        previous = fields.setdefault(marker, set())
        if previous and (kind != "raises" or description in previous):
            failures.append(f"{location} duplicate '{marker}'")
        previous.add(description)
    failures.extend(f"{location} lacks '{marker}'" for marker in required if marker not in fields)
    return failures


def check_source(source: str, path: Path) -> list[str]:
    """Return policy failures for Python source text.

    :param source: Python source text to inspect.
    :param path: Display path used in diagnostics.
    :returns: Human-readable failures; an empty list means success.
    :raises SyntaxError: If the source is not valid Python.
    """
    tree = ast.parse(source, filename=str(path))
    return check_policy(source, path, tuple(ast.walk(tree)))


def check_policy(source: str, path: Path, nodes: tuple[ast.AST, ...]) -> list[str]:
    """Check the line budget, constants and declarations without changing the syntax tree."""
    failures: list[str] = []
    declarations = documented_nodes(nodes)
    count, comments = scan_source_lines(source, nodes, declarations)
    if count > MAX_SOURCE_LINES:
        failures.append(f"{path}: source exceeds 200 lines")
    failures.extend(constant_failures(source, declarations, comments, path))
    declarations.sort(key=lambda node: 0 if isinstance(node, ast.Module) else node.lineno)
    methods = {
        id(member)
        for parent in declarations
        if isinstance(parent, ast.ClassDef)
        for member in parent.body
        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for node in declarations:
        if (
            not isinstance(node, ast.Module)
            and node.name.startswith("_")
            and not (id(node) in methods and node.name in PROTOCOL_METHODS)
        ):
            failures.append(f"{path}:{node.name}: declaration name starts with underscore")
    missing = [node for node in declarations if ast.get_docstring(node) is None]
    if missing:
        names = ", ".join(node.name for node in missing if not isinstance(node, ast.Module))
        failures.append(f"{path}: declaration lacks a docstring: {names or '<module>'}")
    for node in declarations:
        if ast.get_docstring(node) is not None:
            failures.extend(rst_failures(node, path, method=id(node) in methods))
    return failures


def main() -> int:
    """Check all runtime source files and report failures.

    :returns: Zero when every source file satisfies project policy.
    """
    failures: list[str] = []
    error_failures: list[str] = []
    for path in sorted((ROOT / "src" / "lclang").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        nodes = tuple(ast.walk(ast.parse(source, filename=str(path))))
        failures.extend(check_policy(source, path, nodes))
        error_failures.extend(check_errors.check_error_nodes(nodes, path))
    failures.extend(check_errors.check_error_registry())
    failures.extend(error_failures)
    for failure in failures:
        print(failure)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())

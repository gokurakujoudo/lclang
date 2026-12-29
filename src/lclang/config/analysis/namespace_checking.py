"""Check each imported namespace before accepting the enclosing file's overrides.

Defines ``check_namespaces``.
"""

from lclang.config.analysis.expanded_declarations import ExpandedBinding, Expansion
from lclang.config.analysis.import_graph import ImportGraph
from lclang.config.config_document import ConfigImport
from lclang.error import DataModelErrorCode, LclValidationError
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbol_table import is_environment
from lclang.lang.analysis.symbols import Symbol
from lclang.lang.common.binding_names import validate_real_conflicts
from lclang.lang.common.namespace_names import validate_namespace_conflicts


def check_namespaces(
    resolver: ScopeResolver,
    scopes: list[Expansion],
    entries: tuple[ExpandedBinding, ...],
    history: list[Symbol],
    graph: ImportGraph,
) -> None:
    """Check effective names for each independent import and explicit alias.

    :param resolver: Root symbol table with global path conflicts already checked.
    :param scopes: Owner and outer scope for every document occurrence.
    :param entries: All declarations and alias reservations in expansion order.
    :param graph: Directive outcomes for checking optional reservations.
    :param history: Original symbol of each occurrence, including masked and replaced names.
    """
    values: list[dict[str, Symbol]] = [{} for _ in scopes]
    namespaces: list[dict[str, Symbol]] = [{} for _ in scopes]
    for entry, symbol in zip(entries, history, strict=True):
        declaration = entry.declaration
        if isinstance(declaration, ConfigImport):
            edge = graph.edges[entry.expansion.document.document_id, declaration.ordinal]
            if declaration.optional and edge.status == "unresolved":
                continue
            table = namespaces
        else:
            table = values
        owner = entry.expansion.scope_id
        while owner:
            table[owner][symbol.qualified_name] = symbol
            owner = scopes[scopes[owner].document.parent_id or 0].scope_id
        table[0][symbol.qualified_name] = symbol
    values[0] = resolver.bindings
    for index, scope in enumerate(values):
        real = {
            name: symbol
            for name, symbol in scope.items()
            if symbol.kind != "proxy" and not is_environment(symbol)
        }
        if index:
            try:
                validate_real_conflicts(real)
            except LclValidationError as error:
                parent, child = error.binding_names
                resolver.report_conflict(real[parent], real[child])
        try:
            validate_namespace_conflicts(namespaces[index], real)
        except LclValidationError as error:
            namespace, name = error.binding_names
            resolver.report_conflict(
                real[name],
                namespaces[index][namespace],
                DataModelErrorCode.E42_NAMESPACE_BINDING_CONFLICT,
            )
    # An inner error can persist in the enclosing file. Retain each physical
    # diagnostic once without discarding two distinct instances of one file.
    resolver.diagnostics = list(dict.fromkeys(resolver.diagnostics))

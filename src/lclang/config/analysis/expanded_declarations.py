"""Collect configuration bindings in the order produced by source introductions.

Defines ``Expansion``, ``ExpandedBinding``, ``DirectiveSite``, ``join_path``,
``get_expansions``, ``iter_expansion`` and ``iter_local_entries``.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from lclang.config.analysis.import_graph import ImportGraph
from lclang.config.analysis.import_resolution import ImportResolution
from lclang.config.config_document import ConfigDefinition, ConfigImport, ConfigUsing
from lclang.config.tolerant_parser import ConfigFragment, get_config_document, get_config_fragments
from lclang.lang.analysis.analysis_document import AnalysisDocument


@dataclass(frozen=True, slots=True)
class Expansion:
    """Describe the namespace and lexical roots of one physical document.

    :param document: Distinct occurrence, even for repeated sources.
    :param prefix: Complete namespace path from all enclosing named imports.
    :param scope_id: Nearest named import or the root, shared by included sources.
    """

    document: AnalysisDocument
    prefix: str
    scope_id: int


@dataclass(frozen=True, slots=True)
class DirectiveSite:
    """Mark the point before a directive introduces its alias or child.

    :param expansion: Occurrence of the document containing this directive.
    :param declaration: Complete syntax, including the original path expression.
    :param edge: Selection made by the host for this occurrence.
    """

    expansion: Expansion
    declaration: ConfigImport | ConfigUsing
    edge: ImportResolution


@dataclass(frozen=True, slots=True)
class ExpandedBinding:
    """Keep physical syntax separate from the path visible in the outer scope.

    :param expansion: Physical and lexical identity of this occurrence.
    :param declaration: A complete definition, a fragment or a namespace reservation.
    :param local_name: Spelling in the original document.
    """

    expansion: Expansion
    declaration: ConfigDefinition | ConfigFragment | ConfigImport
    local_name: str

    @property
    def qualified_name(self) -> str:
        """Apply all enclosing aliases without changing physical source spans.

        :returns: Full name used by dependency and schema checks.
        """
        return join_path(self.expansion.prefix, self.local_name)


def join_path(prefix: str, name: str) -> str:
    """Attach a relative name to a possibly empty lexical prefix.

    :param prefix: Qualified enclosing path.
    :param name: Relative declaration name.
    :returns: Complete path at the root.
    """
    return f"{prefix}.{name}" if prefix else name


def get_expansions(graph: ImportGraph) -> list[Expansion]:
    """Use the parent path for using and open a fresh local scope for each import.

    :param graph: Document instances numbered in parent-first order.
    :returns: Scope metadata indexed by document ID.
    """
    scopes = [Expansion(graph.documents[0], "", 0)]
    for document in graph.documents[1:]:
        parent = scopes[document.parent_id or 0]
        if document.alias:
            prefix = join_path(parent.prefix, document.alias)
            scopes.append(Expansion(document, prefix, document.document_id))
        else:
            scopes.append(Expansion(document, parent.prefix, parent.scope_id))
    return scopes


def iter_local_entries(
    graph: ImportGraph, expansion: Expansion
) -> Iterator[ExpandedBinding | DirectiveSite | int]:
    """Interleave complete declarations, fragments and child positions in original order.

    :param graph: Outcomes for each introduction.
    :param expansion: Current document and namespace.
    :returns: Local binding, directive or document ID to visit at this position.
    """
    owner = expansion.document
    syntax = owner.syntax
    items = (*get_config_document(syntax).declarations, *get_config_fragments(syntax))
    for item in sorted(items, key=lambda entry: entry.span.start.offset):
        if isinstance(item, (ConfigImport, ConfigUsing)):
            edge = graph.edges[owner.document_id, item.ordinal]
            yield DirectiveSite(expansion, item, edge)
            if isinstance(item, ConfigImport) and edge.status in ("resolved", "unresolved"):
                yield ExpandedBinding(expansion, item, item.alias)
            if edge.document_id is not None:
                yield edge.document_id
        else:
            yield ExpandedBinding(expansion, item, item.name)


def iter_expansion(
    graph: ImportGraph, scopes: list[Expansion]
) -> Iterator[ExpandedBinding | DirectiveSite]:
    """Insert each source exactly at its directive without recursing on the Python stack.

    :param graph: Source graph and directive outcomes.
    :param scopes: Local qualification for the document instances.
    :returns: Directives before their contributions, interleaved with all bindings.
    """
    stack = list(reversed(tuple(iter_local_entries(graph, scopes[0]))))
    while stack:
        item = stack.pop()
        if isinstance(item, int):
            stack.extend(reversed(tuple(iter_local_entries(graph, scopes[item]))))
        else:
            yield item

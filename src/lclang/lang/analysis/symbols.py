"""Static identities and lookup results for one document instance.

Defines ``DocumentKey``, ``Symbol``, ``Reference``, ``SymbolIndex`` and ``UNKNOWN``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from lclang.error import AnalysisDiagnostic
from lclang.lang.ast import LclAstNode
from lclang.lang.common.source_location import SourceOrigin, SourcePosition, SourceSpan
from lclang.lang.types import TypeDescriptor

# Unitless descriptor for a lexical binding whose type must await inference.
# The host type model distinguishes missing information from a known None value.
UNKNOWN = TypeDescriptor("unknown")


@dataclass(frozen=True, slots=True)
class DocumentKey:
    """Distinguish revisions and repeated introductions of the same document.

    :param document_id: Instance number within the analysis.
    :param origin: Logical name and optional physical source path.
    :param revision: Host-supplied revision, independent of the text length.
    :param parent_id: Introducing document instance, if any.
    :param introduction_span: Location of the introduction in the parent.
    """

    document_id: int
    origin: SourceOrigin
    revision: str
    parent_id: int | None = None
    introduction_span: SourceSpan | None = None


@dataclass(frozen=True, slots=True)
class Symbol:
    """Identify a single declaration, including one that was later replaced.

    :param symbol_id: Zero-based identity in this index, independent of the spelling.
    :param name: Final identifier segment.
    :param qualified_name: Complete binding path or local spelling.
    :param kind: Declaration category used to distinguish bindings and proxies.
    :param type: Declared type or the unknown descriptor before inference.
    :param document_id: Source instance, absent for host and builtin declarations.
    :param span: Declared name without a source snapshot, if available.
    :param description: Host-provided documentation.
    """

    symbol_id: int
    name: str
    qualified_name: str
    kind: str
    type: TypeDescriptor
    document_id: int | None
    span: SourceSpan | None
    description: str = ""


@dataclass(frozen=True, slots=True)
class Reference:
    """Describe one use of a name, qualified path or object member.

    :param document_id: Source instance containing the use.
    :param span: Exact identifier or string index, without a source snapshot.
    :param name: Name or full path for lookup, or the member spelling.
    :param kind: Name, path or member access.
    :param symbol_id: Matched binding, absent for unresolved names and ordinary members.
    """

    document_id: int
    span: SourceSpan
    name: str
    kind: str
    symbol_id: int | None


@dataclass(frozen=True, slots=True)
class SymbolIndex:
    """Retain one resolved syntax tree or ordered group of configuration expressions.

    :param document: Revision and instance identity of the input.
    :param symbols: All declarations in identity order, including shadowed declarations.
    :param references: Uses in physical source order, excluding binding sites.
    :param diagnostics: Conflicts discovered without evaluating expressions.
    :param bindings: Effective global bindings, including inferred path prefixes.
    :param masked_names: Exact names whose values must remain private.
    :param visibility: Lexical visibility ranges by local symbol identity.
    :param node_references: Uses keyed by node identity, independent of structural equality.
    :param node_symbols: Binding sites and resolved uses keyed by node identity.
    :param roots: Owning trees that keep the indexed node identities alive.
    """

    document: DocumentKey
    symbols: tuple[Symbol, ...]
    references: tuple[Reference, ...]
    diagnostics: tuple[AnalysisDiagnostic, ...]
    bindings: Mapping[str, Symbol]
    masked_names: frozenset[str]
    visibility: Mapping[int, tuple[SourceSpan, ...]]
    node_references: Mapping[int, Reference] = field(repr=False, compare=False)
    node_symbols: Mapping[int, Symbol] = field(repr=False, compare=False)
    roots: tuple[LclAstNode, ...] = field(repr=False, compare=False)

    def get_reference(self, node: LclAstNode) -> Reference | None:
        """Find a use in this specific parse of the document.

        :param node: A node from an indexed expression.
        :returns: The recorded use, or None for declarations and unrelated nodes.
        """
        return self.node_references.get(id(node))

    def resolve_node(self, node: LclAstNode) -> Symbol | None:
        """Find the declaration at a local binding site or the target of a use.

        :param node: A node from an indexed expression.
        :returns: Its symbol, or None when the node has no lexical binding.
        """
        return self.node_symbols.get(id(node))

    def get_visible_symbols_at(self, position: SourcePosition) -> tuple[Symbol, ...]:
        """Select the nearest visible spelling at a source position.

        Local scopes are recorded from outer to inner. A comprehension target
        can cover the result expression and later clauses in separate ranges.

        :param position: Cursor position in this document.
        :returns: Visible roots and locals, with inner declarations winning ties.
        """
        visible = {name: symbol for name, symbol in self.bindings.items() if "." not in name}
        for identity, ranges in self.visibility.items():
            if any(span.start.offset <= position.offset < span.end.offset for span in ranges):
                symbol = self.symbols[identity]
                visible[symbol.name] = symbol
        return tuple(visible.values())

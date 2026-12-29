"""Collect global and local declarations for one source document.

Defines ``AnalysisTables``, ``SymbolTable`` and ``is_environment``.
"""

from bisect import bisect_left
from collections.abc import Mapping
from copy import copy
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Self

from lclang.error import AnalysisDiagnostic, DataModelErrorCode, LclValidationError, RelatedLocation
from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.symbols import UNKNOWN, DocumentKey, Reference, Symbol, SymbolIndex
from lclang.lang.ast import LclAstNode
from lclang.lang.common.binding_names import validate_real_conflicts
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.lexer import TokenKind
from lclang.lang.engine.lexer.source_tokens import SourceTokens
from lclang.lang.types import TypeDescriptor, TypeSnapshot


@dataclass(slots=True)
class AnalysisTables:
    """Share declaration identities and track references for one analysis pass.

    :param symbols: Ordered declarations across all document instances.
    :param masked_names: Qualified names hidden anywhere in this analysis.
    :param visibility: Source ranges in which each local declaration is visible.
    :param node_symbols: Declaration selected for each semantic node in this pass.
    :param node_references: Individual name occurrences recorded by this pass.
    """

    symbols: list[Symbol] = field(default_factory=list[Symbol])
    masked_names: set[str] = field(default_factory=set[str])
    visibility: dict[int, tuple[SourceSpan, ...]] = field(
        default_factory=dict[int, tuple[SourceSpan, ...]]
    )
    node_symbols: dict[int, Symbol] = field(default_factory=dict[int, Symbol])
    node_references: dict[int, Reference] = field(default_factory=dict[int, Reference])


class SymbolTable:
    """Build an index from one physical source and its declared host bindings."""

    def __init__(
        self,
        source: SourceTokens,
        document_id: int,
        environment: TypeSnapshot | None,
        standard_types: TypeSnapshot | None,
        parent_id: int | None,
        introduction_span: SourceSpan | None,
        *,
        shared: Self | None = None,
    ) -> None:
        """Prepare identifier ranges including expressions embedded in strings.

        :param source: Tokens from the same source revision as the syntax tree.
        :param document_id: Instance number assigned to this source.
        :param environment: Host declarations that take precedence over defaults.
        :param standard_types: Optional default binding catalog.
        :param parent_id: Parent document instance for an introduced source.
        :param introduction_span: Introducing directive in the parent source.
        :param shared: Root whose tables and final bindings this document uses.
        """
        self.document = DocumentKey(
            document_id,
            source.origin,
            source.revision,
            parent_id,
            detach_diagnostic_span(introduction_span) if introduction_span else None,
        )
        self.identifiers = sorted(
            (
                detach_diagnostic_span(token.span)
                for token in (*source.tokens, *source.field_tokens)
                if token.kind is TokenKind.IDENTIFIER
            ),
            key=lambda span: span.start.offset,
        )
        self.offsets = tuple(span.start.offset for span in self.identifiers)
        self.tables: AnalysisTables = AnalysisTables() if shared is None else shared.tables
        self.bindings: dict[str, Symbol] = {} if shared is None else shared.bindings
        self.diagnostics: list[AnalysisDiagnostic] = []
        for snapshot in (standard_types, environment):
            if snapshot is not None:
                for name, binding in snapshot.bindings.items():
                    if (
                        name in self.bindings
                        and standard_types
                        and standard_types.bindings[name] == binding
                    ):
                        continue
                    annotation = binding.type
                    if binding.masked:
                        annotation = UNKNOWN
                    elif binding.kind == "enum":
                        annotation = TypeDescriptor("class", name=binding.type.name)
                    self.bindings[name] = self.add_symbol(
                        name,
                        binding.kind,
                        binding.span,
                        binding.masked,
                        annotation=annotation,
                        description="" if binding.masked else binding.description,
                        external=True,
                    )

    def derive_document(
        self, source: SourceTokens, document_id: int, parent_id: int | None, span: SourceSpan | None
    ) -> Self:
        """Index fresh token positions while retaining the analysis-wide symbol identities.

        :param source: Tokens for this occurrence of an introduced document.
        :param document_id: Unique identity even for repeated uses of one file.
        :param parent_id: Document containing the directive.
        :param span: Range of the directive in that document.
        :returns: Resolver with independent source coordinates and diagnostics.
        """
        return type(self)(source, document_id, None, None, parent_id, span, shared=self)

    def derive_target(self, bindings: dict[str, Symbol], paths: Self | None = None) -> Self:
        """Resolve paths against the bindings visible when the directive is reached.

        :param bindings: Binding view at the directive, before later overrides.
        :param paths: Target pass collecting references across the expansion.
            Omit to start a new pass.
        :returns: Resolver with this document's positions and separate path references.
        """
        local = copy(self)
        local.bindings = bindings
        local.tables = replace(
            self.tables,
            node_symbols={} if paths is None else paths.tables.node_symbols,
            node_references={} if paths is None else paths.tables.node_references,
        )
        return local

    def get_name_spans(self, start: int, end: int) -> tuple[SourceSpan, ...]:
        """Find the identifiers between two physical source offsets.

        :param start: Inclusive start of the syntax fragment.
        :param end: Exclusive end of the fragment.
        :returns: Exact ranges, excluding punctuation, comments and surrounding trivia.
        """
        return tuple(
            self.identifiers[bisect_left(self.offsets, start) : bisect_left(self.offsets, end)]
        )

    def add_symbol(
        self,
        name: str,
        kind: str,
        span: SourceSpan | None,
        masked: bool = False,
        *,
        annotation: TypeDescriptor = UNKNOWN,
        description: str = "",
        external: bool = False,
    ) -> Symbol:
        """Assign an identity before choosing the effective declaration.

        :param name: Local name or complete global path.
        :param kind: Category of the declaration.
        :param span: Name at its declaration, absent for synthetic prefixes.
        :param masked: Whether to retain an exact-name privacy marker.
        :param annotation: Declared type, if known.
        :param description: Optional host documentation.
        :param external: Whether the declaration came from an external type catalog.
        :returns: The newly allocated symbol, even if its spelling already exists.
        """
        symbol = Symbol(
            len(self.tables.symbols),
            name.rpartition(".")[2],
            name,
            kind,
            annotation,
            None if external else self.document.document_id,
            detach_diagnostic_span(span) if span else None,
            description,
        )
        self.tables.symbols.append(symbol)
        if masked:
            self.tables.masked_names.add(name)
        return symbol

    def select_bindings(self, definitions: Mapping[str, Symbol]) -> None:
        """Select effective names and infer missing path prefixes.

        :param definitions: Last declaration for each path in source order.
        """
        for name, symbol in definitions.items():
            if symbol.kind not in {"runtime", "proxy"} or name not in self.bindings:
                self.bindings[name] = symbol
        real = [
            name
            for name, symbol in self.bindings.items()
            if symbol.kind != "proxy" and not is_environment(symbol)
        ]
        try:
            validate_real_conflicts(real)
        except LclValidationError as error:
            ancestor, descendant = error.binding_names
            self.report_conflict(self.bindings[ancestor], self.bindings[descendant])
        for name in tuple(self.bindings):
            parts = name.split(".")
            for length in range(1, len(parts)):
                path = ".".join(parts[:length])
                if path not in self.bindings:
                    self.bindings[path] = self.add_symbol(path, "proxy", None)

    def report_conflict(
        self,
        ancestor: Symbol,
        descendant: Symbol,
        code: DataModelErrorCode = DataModelErrorCode.E41_SCOPED_BINDING_PREFIX_CONFLICT,
    ) -> None:
        """Report the conflicting path at its source declaration when available.

        :param ancestor: Real binding where the path would require a proxy.
        :param descendant: Real binding under the same prefix.
        :param code: Registration conflict or explicit namespace collision.
        """
        primary, other = (
            (ancestor, descendant) if descendant.document_id is None else (descendant, ancestor)
        )
        related = (
            ()
            if other.span is None
            else (
                RelatedLocation(
                    other.span, "Conflicting declaration.", document_id=other.document_id
                ),
            )
        )
        self.diagnostics.append(
            AnalysisDiagnostic(
                code,
                "error",
                f"Binding '{ancestor.qualified_name}' cannot also be a prefix "
                f"of '{descendant.qualified_name}'.",
                primary.span,
                document_id=primary.document_id,
                related_locations=related,
            )
        )

    def freeze(self, roots: tuple[LclAstNode, ...]) -> SymbolIndex:
        """Publish independent, read-only collections for the current document.

        :param roots: Expressions whose nodes supply the identity keys.
        :returns: An index whose references follow physical order.
        """
        return SymbolIndex(
            self.document,
            tuple(self.tables.symbols),
            tuple(
                sorted(self.tables.node_references.values(), key=lambda ref: ref.span.start.offset)
            ),
            tuple(self.diagnostics),
            MappingProxyType(self.bindings.copy()),
            frozenset(self.tables.masked_names),
            MappingProxyType(self.tables.visibility.copy()),
            MappingProxyType(self.tables.node_references.copy()),
            MappingProxyType(self.tables.node_symbols.copy()),
            roots,
        )


def is_environment(symbol: Symbol) -> bool:
    """Recognize the standard scoped environment utility by its declared type.

    :param symbol: Candidate global declaration.
    :returns: Whether the binding permits explicit descendants and dynamic fallback.
    """
    return (
        symbol.qualified_name == "env"
        and symbol.type.kind == "generic"
        and symbol.type.name == "Environment"
    )

"""Collect global and local declarations for one source document.

Defines ``SymbolTable`` and ``is_environment``.
"""

from bisect import bisect_left
from collections.abc import Mapping
from types import MappingProxyType

from lclang.error import AnalysisDiagnostic, DataModelErrorCode, LclValidationError, RelatedLocation
from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.symbols import UNKNOWN, DocumentKey, Reference, Symbol, SymbolIndex
from lclang.lang.ast import LclAstNode
from lclang.lang.common.binding_names import validate_real_conflicts
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.lexer import TokenKind
from lclang.lang.engine.lexer.source_tokens import SourceTokens
from lclang.lang.types import TypeDescriptor, TypeSnapshot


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
    ) -> None:
        """Prepare identifier ranges including expressions embedded in strings.

        :param source: Tokens from the same source revision as the syntax tree.
        :param document_id: Instance number assigned to this source.
        :param environment: Host declarations that take precedence over defaults.
        :param standard_types: Optional default binding catalog.
        :param parent_id: Parent document instance for an introduced source.
        :param introduction_span: Introducing directive in the parent source.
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
        self.symbols: list[Symbol] = []
        self.bindings: dict[str, Symbol] = {}
        self.masked_names: set[str] = set()
        self.visibility: dict[int, tuple[SourceSpan, ...]] = {}
        self.node_symbols: dict[int, Symbol] = {}
        self.node_references: dict[int, Reference] = {}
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
            len(self.symbols),
            name.rpartition(".")[2],
            name,
            kind,
            annotation,
            None if external else self.document.document_id,
            detach_diagnostic_span(span) if span else None,
            description,
        )
        self.symbols.append(symbol)
        if masked:
            self.masked_names.add(name)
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
            tuple(self.symbols),
            tuple(sorted(self.node_references.values(), key=lambda ref: ref.span.start.offset)),
            tuple(self.diagnostics),
            MappingProxyType(self.bindings.copy()),
            frozenset(self.masked_names),
            MappingProxyType(self.visibility.copy()),
            MappingProxyType(self.node_references.copy()),
            MappingProxyType(self.node_symbols.copy()),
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

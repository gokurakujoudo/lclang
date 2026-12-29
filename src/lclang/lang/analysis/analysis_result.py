"""Immutable results and location queries for one analysis.

Defines ``AnalysisResult``, ``resolve_cursor``, ``freeze_result`` and ``get_document``.
"""

from bisect import bisect_right
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from lclang.error import AnalysisDiagnostic, DataModelErrorCode, LclValidationError
from lclang.lang.analysis.analysis_context import AnalysisContext, Completion, SignatureHelp
from lclang.lang.analysis.analysis_document import AnalysisDocument, TypedExpression
from lclang.lang.analysis.completions import Cursor, find_cursor, get_completions
from lclang.lang.analysis.expression_ranges import TypeRanges, index_expression_ranges
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.query_index import QueryBuilder, QueryIndex, QuerySettings
from lclang.lang.analysis.symbol_navigation import SymbolNavigation, build_navigation
from lclang.lang.analysis.symbols import Reference, Symbol
from lclang.lang.common.source_location import SourcePosition
from lclang.lang.types import TypeDescriptor


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """Keep semantic evidence tied to its original source revisions.

    :param documents: Root and introduced source snapshots in expansion order.
    :param symbols: Declarations, including shadowed bindings.
    :param expression_types: Inferred types for expressions in the snapshots.
    :param references: Uses of local, global and member names.
    :param diagnostics: Structured issues found without executing the source.
    """

    documents: tuple[AnalysisDocument, ...]
    symbols: tuple[Symbol, ...]
    expression_types: tuple[TypedExpression, ...]
    references: tuple[Reference, ...]
    diagnostics: tuple[AnalysisDiagnostic, ...]
    _queries: tuple[QueryIndex, ...] = field(default=(), init=False, repr=False, compare=False)

    _navigation: SymbolNavigation = field(init=False, repr=False, compare=False)
    _ranges: TypeRanges = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Index the immutable evidence once for all navigation queries."""
        object.__setattr__(self, "_navigation", build_navigation(self.symbols, self.references))
        object.__setattr__(self, "_ranges", index_expression_ranges(self.expression_types))

    def find_definition_at(
        self, position: SourcePosition, *, document_id: int = 0
    ) -> Symbol | None:
        """Find the declaration selected by a use or declaration token.

        :param position: Code-point position within the original source revision.
        :param document_id: Source instance containing the query.
        :returns: Selected symbol or None for an unresolved name or a gap.
            External declarations need not carry a physical source span.
        :raises LclValidationError: If the document or position is invalid.
        """
        document = get_document(self, document_id)
        offset = document.syntax.source.get_offset_at(position)
        return self._navigation.find_definition_at(offset, document_id=document_id)

    def find_references_of(
        self, position: SourcePosition, *, document_id: int = 0
    ) -> tuple[Reference, ...]:
        """Find all uses of the binding at the given position.

        :param position: Code-point position of a declaration or use.
        :param document_id: Source instance containing the query.
        :returns: References across this analysis in document and source order.
            Unresolved tokens and gaps have no references.
        :raises LclValidationError: If the document or position is invalid.
        """
        document = get_document(self, document_id)
        offset = document.syntax.source.get_offset_at(position)
        return self._navigation.find_references_of(offset, document_id=document_id)

    def get_context_at(
        self, position: SourcePosition, *, document_id: int = 0
    ) -> AnalysisContext | None:
        """Look up the local scope and semantic evidence at the cursor.

        :param position: Source position from the selected document.
        :param document_id: Document instance within this result.
        :returns: Cursor context, or None outside analyzable source.
        :raises LclValidationError: If the document or position is invalid.
        """
        cursor = resolve_cursor(get_document(self, document_id), self._queries, position)
        return cursor.context if cursor else None

    def get_signature_at(
        self, position: SourcePosition, *, document_id: int = 0
    ) -> SignatureHelp | None:
        """Identify the innermost call and its active argument.

        :param position: Source position from the selected document.
        :param document_id: Document instance within this result.
        :returns: Applicable signatures, or None outside a known call.
        :raises LclValidationError: If the document or position is invalid.
        """
        context = self.get_context_at(position, document_id=document_id)
        return context.signature if context else None

    def get_completions_at(
        self, position: SourcePosition, *, document_id: int = 0
    ) -> tuple[Completion, ...]:
        """List the available edits without consulting a runtime object.

        :param position: Source position from the selected document.
        :param document_id: Document instance within this result.
        :returns: Matching edits with their ranges in the original source.
        :raises LclValidationError: If the document or position is invalid.
        """
        cursor = resolve_cursor(get_document(self, document_id), self._queries, position)
        return get_completions(self._queries[document_id], cursor) if cursor else ()

    def get_type_at(
        self, position: SourcePosition, *, document_id: int = 0
    ) -> TypeDescriptor | None:
        """Find the smallest expression containing the indicated code point.

        :param position: Source position from the selected document.
        :param document_id: Document instance within this result.
        :returns: Inferred type, including unknown, or None outside expressions.
        :raises LclValidationError: If the document or position is invalid.
        """
        document = get_document(self, document_id)
        offset = document.syntax.source.get_offset_at(position)
        ranges = self._ranges.get(document_id, ())
        index = bisect_right(ranges, offset, key=lambda item: item[0])
        return ranges[index - 1][1] if index else None


def resolve_cursor(
    document: AnalysisDocument, queries: tuple[QueryIndex, ...], position: SourcePosition
) -> Cursor | None:
    """Validate a query even if a work limit prevented semantic analysis.

    :param document: Selected source revision.
    :param queries: Immutable semantic evidence in document order.
    :param position: Caller-supplied cursor position.
    :returns: Cursor evidence, or None when no index covers this position.
    :raises LclValidationError: If the document or position is invalid.
    """
    syntax = document.syntax
    if not queries:
        syntax.source.get_offset_at(position)
        return None
    return find_cursor(queries[document.document_id], syntax, position)


def freeze_result[T: AnalysisResult](
    construct: Callable[
        [
            tuple[AnalysisDocument, ...],
            tuple[Symbol, ...],
            tuple[TypedExpression, ...],
            tuple[Reference, ...],
            tuple[AnalysisDiagnostic, ...],
        ],
        T,
    ],
    documents: tuple[AnalysisDocument, ...],
    state: InferenceState,
    diagnostics: tuple[AnalysisDiagnostic, ...],
    settings: Iterable[QuerySettings] = (QuerySettings(),),
) -> T:
    """Publish expression evidence and cursor indexes from one completed pass.

    :param construct: Result constructor with any adapter-specific fields supplied.
    :param documents: Source instances in expansion order.
    :param state: Completed solver state.
    :param diagnostics: Syntax and semantic issues in the adapter's public order.
    :param settings: Per-document names, overrides and hints in expansion order.
    :returns: The frozen result with one independent index per document.
    """
    expressions = sorted(
        state.expressions.values(),
        key=lambda item: (item.document_id, item.span.start.offset, -item.span.end.offset),
    )
    references = sorted(
        state.references.values(), key=lambda ref: (ref.document_id, ref.span.start.offset)
    )
    result = construct(
        documents, tuple(state.symbols), tuple(expressions), tuple(references), diagnostics
    )
    builder = QueryBuilder(state)
    queries = tuple(builder.freeze_document(i, view) for i, view in enumerate(settings))
    object.__setattr__(result, "_queries", queries)
    return result


def get_document(result: AnalysisResult, document_id: int) -> AnalysisDocument:
    """Check an analysis-local document identifier.

    :param result: Immutable analysis snapshot.
    :param document_id: Zero-based expansion identifier.
    :returns: The selected document.
    :raises LclValidationError: If the identifier does not select a document.
    """
    if type(document_id) is not int or not 0 <= document_id < len(result.documents):
        raise LclValidationError(
            "unknown analysis document", code=DataModelErrorCode.E82_UNKNOWN_DOCUMENT
        )
    return result.documents[document_id]

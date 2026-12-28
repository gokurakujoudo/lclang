"""Immutable results and location queries for one analysis.

Defines ``AnalysisResult``, ``get_document``.
"""

from dataclasses import dataclass

from lclang.lang.analysis.symbols import Reference, Symbol

from lclang.error import AnalysisDiagnostic, DataModelErrorCode, LclValidationError
from lclang.lang.analysis.analysis_document import AnalysisDocument, TypedExpression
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
        candidates = (
            item
            for item in self.expression_types
            if item.document_id == document_id
            and item.span.start.offset <= offset < item.span.end.offset
        )
        best = min(
            candidates, key=lambda item: item.span.end.offset - item.span.start.offset, default=None
        )
        return best.type if best is not None else None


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

"""Freeze analysis evidence and source introductions for one configuration.

Defines ``ConfigAnalysisResult`` and ``build_config_result``.
"""

from dataclasses import dataclass, replace

from lclang.config.analysis.import_resolution import ImportResolution
from lclang.lang.analysis.analysis_document import AnalysisDocument
from lclang.lang.analysis.analysis_result import AnalysisResult
from lclang.lang.analysis.inference_state import InferenceState


@dataclass(frozen=True, slots=True)
class ConfigAnalysisResult(AnalysisResult):
    """Retain the source directives alongside language analysis results.

    :param documents: Source instances in expansion order.
    :param symbols: Lexical declarations, including overridden definitions.
    :param expression_types: Inferred types at original source positions.
    :param references: Name, path and member uses.
    :param diagnostics: Syntax and analysis issues in source order.
    :param imports: Resolution outcome for each source directive.
    """

    imports: tuple[ImportResolution, ...]


def build_config_result(
    documents: tuple[AnalysisDocument, ...],
    state: InferenceState,
    imports: tuple[ImportResolution, ...],
) -> ConfigAnalysisResult:
    """Combine the shared expression results with directive outcomes.

    :param documents: Input documents in expansion order.
    :param state: Completed inference over all occurrences.
    :param imports: Outcomes in source order.
    :returns: Independent configuration analysis evidence.
    """
    diagnostics = [
        replace(
            issue,
            document_id=document.document_id,
            related_locations=tuple(
                replace(location, document_id=document.document_id)
                for location in issue.related_locations
            ),
        )
        for document in documents
        for issue in document.syntax.diagnostics
    ]
    diagnostics.extend(state.diagnostics)
    diagnostics.sort(
        key=lambda item: (item.document_id or 0, item.span.start.offset if item.span else -1)
    )
    return ConfigAnalysisResult(
        documents,
        tuple(state.symbols),
        tuple(
            sorted(
                state.expressions.values(),
                key=lambda item: (item.document_id, item.span.start.offset, -item.span.end.offset),
            )
        ),
        tuple(
            sorted(
                state.references.values(), key=lambda ref: (ref.document_id, ref.span.start.offset)
            )
        ),
        tuple(diagnostics),
        imports,
    )

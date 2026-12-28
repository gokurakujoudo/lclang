"""Freeze analysis evidence and source introductions for one configuration.

Defines ``ConfigAnalysisResult`` and ``build_config_result``.
"""

from dataclasses import dataclass

from lclang.config.analysis.import_resolution import ImportResolution
from lclang.lang.analysis.analysis_result import AnalysisResult
from lclang.lang.analysis.expression_analysis import build_result
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.engine.parser.tolerant_parse_result import TolerantParseResult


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
    syntax: TolerantParseResult,
    state: InferenceState,
    imports: tuple[ImportResolution, ...],
) -> ConfigAnalysisResult:
    """Combine the shared expression results with directive outcomes.

    :param syntax: Original editor snapshot.
    :param state: Completed single-document inference.
    :param imports: Outcomes in source order.
    :returns: Independent configuration analysis evidence.
    """
    result = build_result(syntax, state)
    diagnostics = sorted(
        result.diagnostics, key=lambda issue: issue.span.start.offset if issue.span else -1
    )
    return ConfigAnalysisResult(
        result.documents,
        result.symbols,
        result.expression_types,
        result.references,
        tuple(diagnostics),
        imports,
    )

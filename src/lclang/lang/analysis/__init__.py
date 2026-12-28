"""Static expression analysis and source queries.

Exports ``AnalysisOptions``, ``AnalysisDocument``, ``TypedExpression``, ``AnalysisResult``,
``Reference``, ``Symbol`` and ``analyze_expression``.
"""

from lclang.lang.analysis.analysis_document import AnalysisDocument, TypedExpression
from lclang.lang.analysis.analysis_options import AnalysisOptions
from lclang.lang.analysis.analysis_result import AnalysisResult
from lclang.lang.analysis.expression_analysis import analyze_expression
from lclang.lang.analysis.symbols import Reference, Symbol

# Unitless public names cover the records returned by expression analysis.
__all__ = [
    "AnalysisOptions",
    "AnalysisDocument",
    "TypedExpression",
    "AnalysisResult",
    "Reference",
    "Symbol",
    "analyze_expression",
]

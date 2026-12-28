"""Source identities and inferred expression ranges.

Defines ``AnalysisDocument``, ``TypedExpression``.
"""

from dataclasses import dataclass

from lclang.lang.engine.parser.tolerant_parse_result import TolerantParseResult

from lclang.lang.common.source_location import SourceSpan
from lclang.lang.types import TypeDescriptor


@dataclass(frozen=True, slots=True)
class AnalysisDocument:
    """Identify one expansion of an editor document.

    :param document_id: Local identifier. Zero denotes the root.
    :param syntax: Original syntax and coordinate index for this revision.
    :param parent_id: Document that introduced this expansion.
    :param introduction_span: Location of the introducing directive in the parent.
    :param alias: Optional name that isolates imported declarations.
    """

    document_id: int
    syntax: TolerantParseResult
    parent_id: int | None = None
    introduction_span: SourceSpan | None = None
    alias: str | None = None


@dataclass(frozen=True, slots=True)
class TypedExpression:
    """Record an inferred type at its original physical range.

    :param document_id: Expansion containing the expression.
    :param span: Original source extent.
    :param type: Inferred descriptor, possibly unknown.
    """

    document_id: int
    span: SourceSpan
    type: TypeDescriptor

"""Per-analysis type evidence for syntax nodes and lexical bindings.

Defines ``describe_type``, ``iter_type_labels``, ``InferenceState``.
"""

from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Literal

from lclang.error import AnalysisDiagnostic, LanguageErrorCode
from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.analysis_document import TypedExpression
from lclang.lang.analysis.analysis_options import AnalysisOptions
from lclang.lang.analysis.call_results import CallResolution
from lclang.lang.analysis.parameter_evidence import ParameterEvidence
from lclang.lang.analysis.record_fields import RecordEvidence
from lclang.lang.analysis.symbols import Reference, Symbol, SymbolIndex
from lclang.lang.analysis.type_compatibility import UNKNOWN
from lclang.lang.ast import LclAstNode
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.types import MemberSpec, TypeDeclaration, TypeDescriptor
from lclang.lang.types.type_descriptor import get_display_name

# Limits for human-readable labels, in nested components and Unicode code
# points. Stop before expanding repeated subtrees into unreadable messages.
TYPE_LABEL_DEPTH = 32
TYPE_LABEL_LENGTH = 512


def iter_type_labels(value: TypeDescriptor, depth: int) -> Iterator[str]:
    """Yield only the requested prefix of a structural type.

    :param value: Detached type, possibly sharing a subtree in several positions.
    :param depth: Number of enclosing type constructors.
    :returns: Labels and punctuation in display order.
    """
    if depth >= TYPE_LABEL_DEPTH:
        yield "…"
    elif value.kind in ("union", "generic"):
        generic = value.kind == "generic"
        if generic:
            yield f"{value.name}["
        for index, arg in enumerate(value.args):
            if index:
                yield ", " if generic else " | "
            yield from iter_type_labels(arg, depth + 1)
        if generic:
            yield "]"
    elif value.kind == "class":
        yield f"type[{value.name}]"
    else:
        yield get_display_name(value) or {"unknown": "Unknown", "none": "None"}.get(
            value.kind, value.kind
        )


def describe_type(value: TypeDescriptor) -> str:
    """Display a structural type without source text or runtime values.

    :param value: Type to explain.
    :returns: Compact type label for diagnostics.
    """
    parts: list[str] = []
    remaining = TYPE_LABEL_LENGTH
    for label in iter_type_labels(value, 0):
        if len(label) > remaining:
            parts.append(label[:remaining])
            return "".join(parts)[:-1] + "…"
        parts.append(label)
        remaining -= len(label)
    return "".join(parts)


class InferenceState:
    """Accumulate a single pass without mutating syntax or host declarations."""

    def __init__(
        self,
        scope: SymbolIndex,
        declarations: Mapping[str, TypeDeclaration],
        options: AnalysisOptions,
    ) -> None:
        """Copy the lexical index and keep type evidence local to this pass.

        :param scope: Lexical bindings resolved before type inference.
        :param declarations: Standard and host type definitions.
        :param options: Frozen analysis policy.
        """
        self.scope = scope
        self.options = options
        self.declarations = declarations
        self.document_id = scope.document.document_id
        self.deferred_accesses: set[int] = set()
        self.receiver_checks: dict[tuple[int, int], ParameterEvidence] = {}
        self.symbols = list(scope.symbols)
        self.references = dict(scope.node_references)
        self.member_ids: dict[tuple[str, str], int] = {}
        self.expressions: dict[int, TypedExpression] = {}
        self.records = RecordEvidence()
        self.diagnostics = list(scope.diagnostics)
        self.masked = False
        self.calls: dict[int, CallResolution] = {}
        self.expected_types: dict[int, TypeDescriptor] = {}

    def read(self, node: LclAstNode) -> TypeDescriptor:
        """Look up an occurrence by identity, keeping equal literals separate.

        :param node: Original expression or binding occurrence.
        :returns: Recorded type, or unknown for an expression with no evidence.
        """
        item = self.expressions.get(id(node))
        return item.type if item else UNKNOWN

    def record(self, node: LclAstNode, value: TypeDescriptor) -> None:
        """Save type information at an exact source location.

        :param node: Original expression.
        :param value: Inferred result.
        """
        self.expressions[id(node)] = TypedExpression(
            self.document_id, detach_diagnostic_span(node.span), value
        )

    def set_binding(self, symbol: Symbol, value: TypeDescriptor) -> None:
        """Update just the matching declaration, preserving shadowed symbols.

        :param symbol: Identity assigned by lexical indexing.
        :param value: Current evidence about this binding.
        """
        self.symbols[symbol.symbol_id] = replace(symbol, type=value)

    def record_member(
        self, node: LclAstNode, reference: Reference, owner: str, member: MemberSpec
    ) -> None:
        """Share a declared member identity across its uses.

        :param node: Attribute access.
        :param reference: Unresolved lexical member use.
        :param owner: Nominal type declaring the member.
        :param member: Static member declaration.
        """
        key = (owner, member.name)
        if key not in self.member_ids:
            identifier = len(self.symbols)
            self.member_ids[key] = identifier
            self.symbols.append(
                Symbol(
                    identifier,
                    member.name,
                    f"{owner}.{member.name}",
                    member.kind,
                    member.type,
                    None,
                    member.span,
                    member.description,
                )
            )
        self.references[id(node)] = replace(reference, symbol_id=self.member_ids[key])

    def report(
        self,
        code: LanguageErrorCode,
        span: SourceSpan,
        message: str,
        *,
        severity: Literal["error", "warning", "information"] = "error",
        expected: TypeDescriptor | None = None,
        actual: TypeDescriptor | None = None,
    ) -> None:
        """Append a structured issue without retaining the source snapshot.

        :param code: Registered failure reason.
        :param span: Primary occurrence.
        :param message: Diagnostic summary.
        :param severity: Error, warning or information label.
        :param expected: Required type, if applicable.
        :param actual: Inferred type, if available.
        """
        self.diagnostics.append(
            AnalysisDiagnostic(
                str(code),
                severity,
                "Type issue in a masked definition." if self.masked else message,
                span,
                document_id=self.document_id,
                expected_type=describe_type(expected) if expected and not self.masked else None,
                actual_type=describe_type(actual) if actual and not self.masked else None,
            )
        )

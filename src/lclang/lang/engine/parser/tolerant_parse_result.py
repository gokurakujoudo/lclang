"""Immutable document revisions and their internal parser evidence.

Defines ``TolerantParseResult``, ``build_parse_result``, ``get_strict_expression``,
``get_expression_fragments`` and ``get_source_tokens``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from lclang.error import AnalysisDiagnostic, LanguageErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.ast import LclAstNode
from lclang.lang.common.source_index import SourceIndex
from lclang.lang.common.source_location import SourceOrigin, SourcePosition, SourceSpan
from lclang.lang.engine.lexer.source_tokens import SourceTokens
from lclang.lang.engine.lexer.token import Token
from lclang.lang.engine.parser.syntax_context import SyntaxContext, find_syntax_context
from lclang.lang.engine.parser.syntax_node import SyntaxNode


@guard_constructor(LclValidationError, LanguageErrorCode.E21_EXPRESSION_PARSING_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class TolerantParseResult:
    """Keep one editor revision and its syntax without exposing an executable tree.

    :param kind: Expression or configuration document.
    :param origin: Host-provided source identity.
    :param revision: Host version of the source, independent of the grammar.
    :param source: Coordinate index of the original text.
    :param document: Root of the editor syntax tree.
    :param tokens: Legal outer tokens in source order.
    :param comments: Ranges of physical comments.
    :param newlines: Physical line breaks, including those inside string literals.
    :param incomplete_nodes: Unfinished or rejected nodes in the document.
    :param diagnostics: Detached issues ordered by source position.
    """

    kind: Literal["expression", "config"]
    origin: SourceOrigin
    revision: str
    source: SourceIndex
    document: SyntaxNode
    tokens: tuple[Token, ...] = field(repr=False)
    comments: tuple[SourceSpan, ...]
    newlines: tuple[SourceSpan, ...]
    incomplete_nodes: tuple[SyntaxNode, ...]
    diagnostics: tuple[AnalysisDiagnostic, ...]
    _strict: LclAstNode | None = field(default=None, init=False, repr=False, compare=False)
    _fragments: tuple[LclAstNode, ...] = field(default=(), init=False, repr=False, compare=False)
    _lexical: SourceTokens | None = field(default=None, init=False, repr=False, compare=False)
    _assignments: tuple[tuple[SourceSpan, str], ...] = field(
        default=(), init=False, repr=False, compare=False
    )

    def get_context_at(self, position: SourcePosition) -> SyntaxContext | None:
        """Find the innermost syntax and call at an original source position.

        :param position: Consistent LCL line, column and code-point offset.
        :returns: Cursor context, or None inside a comment.
        :raises LclValidationError: If the position disagrees with this document.
        """
        offset = self.source.get_offset_at(position)
        if any(span.start.offset <= offset <= span.end.offset for span in self.comments):
            return None
        target = next(
            (
                name
                for span, name in self._assignments
                if span.start.offset <= offset <= span.end.offset
            ),
            None,
        )
        return find_syntax_context(self.document, get_source_tokens(self), position, target)


def build_parse_result(
    kind: Literal["expression", "config"],
    source_tokens: SourceTokens,
    document: SyntaxNode,
    incomplete_nodes: tuple[SyntaxNode, ...],
    diagnostics: tuple[AnalysisDiagnostic, ...],
    *,
    strict_expression: LclAstNode | None = None,
    fragments: tuple[LclAstNode, ...] = (),
    assignments: tuple[tuple[SourceSpan, str], ...] = (),
) -> TolerantParseResult:
    """Bind syntax, tokens and analysis inputs to one immutable revision.

    :param kind: Document grammar.
    :param source_tokens: Lexer evidence for the entire document.
    :param document: Editor-only syntax tree.
    :param incomplete_nodes: Unfinished structures and rejected input.
    :param diagnostics: Detached syntax diagnostics.
    :param strict_expression: Original strict root, only for a valid expression.
    :param fragments: Complete local roots suitable for partial static analysis.
    :param assignments: Configuration declaration ranges and qualified names.
    :returns: Document result for editor and internal analysis queries.
    """
    result = TolerantParseResult(
        kind,
        source_tokens.origin,
        source_tokens.revision,
        source_tokens.source,
        document,
        source_tokens.tokens,
        source_tokens.comments,
        source_tokens.newlines,
        incomplete_nodes,
        diagnostics,
    )
    object.__setattr__(result, "_strict", strict_expression)
    object.__setattr__(result, "_fragments", fragments)
    object.__setattr__(result, "_lexical", source_tokens)
    object.__setattr__(result, "_assignments", assignments)
    return result


def get_strict_expression(result: TolerantParseResult) -> LclAstNode | None:
    """Retrieve the strict original expression for internal semantic passes.

    :param result: Editor parse result.
    :returns: Complete original AST or None for incomplete input and documents.
    """
    # Only these three module-local adapters expose parser evidence to analysis.
    return result._strict  # pyright: ignore[reportPrivateUsage]


def get_expression_fragments(result: TolerantParseResult) -> tuple[LclAstNode, ...]:
    """Retrieve complete local trees without recovery placeholders.

    :param result: Editor parse result.
    :returns: Original expression, or its independently usable subtrees.
    """
    return result._fragments  # pyright: ignore[reportPrivateUsage]


def get_source_tokens(result: TolerantParseResult) -> SourceTokens:
    """Recover the source tokens, including nested f-string fields.

    :param result: Editor parse result.
    :returns: Lexical evidence for this revision.
    """
    lexical = result._lexical  # pyright: ignore[reportPrivateUsage]
    return lexical or SourceTokens(
        result.origin,
        result.revision,
        result.source,
        result.tokens,
        (),
        result.comments,
        result.newlines,
    )

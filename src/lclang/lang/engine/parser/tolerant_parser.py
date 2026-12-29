"""Expression parsing for a single, possibly unfinished editor revision.

Defines ``parse_expression_tolerant``, ``parse_expression_fragment``,
``make_syntax_diagnostic`` and ``recover_fields``.
"""

from dataclasses import replace

from lclang.error import (
    AnalysisDiagnostic,
    GeneralErrorCode,
    LanguageErrorCode,
    LclError,
    LclSyntaxError,
    LclValidationError,
)
from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.error.operation_guard import guard_failure
from lclang.lang.ast import LclAstNode
from lclang.lang.common.identifiers import SourceName
from lclang.lang.common.language_version import LCL_V1, LanguageVersion
from lclang.lang.common.source_index import SourceIndex
from lclang.lang.common.source_location import SourceOrigin, SourcePosition, SourceSpan
from lclang.lang.engine.lexer.source_tokens import SourceTokens, scan_editable_tokens
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT
from lclang.lang.engine.parser.error_recovery import recover_expression, recover_lexical_regions
from lclang.lang.engine.parser.pratt_parser import parse_tokens
from lclang.lang.engine.parser.syntax_node import (
    SyntaxNode,
    find_incomplete_nodes,
    project_expression,
)
from lclang.lang.engine.parser.tolerant_parse_result import TolerantParseResult, build_parse_result


def make_syntax_diagnostic(
    error: LclError, fallback: SourceSpan, *, masked: bool
) -> AnalysisDiagnostic:
    """Detach a strict failure while retaining its code and opening locations.

    :param error: Original parser or scanner failure.
    :param fallback: Expression range for a failure without a primary location.
    :param masked: Whether the owning declaration suppresses source-specific messages.
    :returns: Immutable error record without source buffers or exception objects.
    """
    message = (
        "Invalid expression in a masked definition." if masked or error.masked else error.message
    )
    return AnalysisDiagnostic(
        error.code,
        "error",
        message,
        error.span or fallback,
        related_locations=error.related_locations,
    )


def recover_fields(
    source: SourceTokens,
    syntax: SyntaxNode,
    fragments: tuple[LclAstNode, ...],
    rejected: list[list[LclSyntaxError]],
) -> tuple[SyntaxNode, tuple[LclAstNode, ...]]:
    """Recover field structure inside a rejected interpolated string.

    :param source: Lexical streams at each interpolation level.
    :param syntax: Outer expression syntax.
    :param fragments: Complete outer subtrees retained during recovery.
    :param rejected: Lexer failures local to each replacement field.
    :returns: Syntax and complete expression fragments including replacement fields.
    """
    children = list(syntax.children)
    roots = list(fragments)
    for index, stream in enumerate(source.field_streams[:RECOVERY_LIMIT]):
        if any(
            node.span.start.offset < stream[-1].span.end.offset <= node.span.end.offset
            for node in roots
        ):
            continue
        if rejected[index]:
            span = replace(stream[-1].span, start=stream[0].span.start)
            field, usable = recover_lexical_regions(stream, rejected[index], span)
        else:
            field, usable = recover_expression(stream)
        children.append(field)
        roots.extend(usable)
    children.sort(key=lambda child: child.span.start.offset)
    roots.sort(key=lambda node: node.span.start.offset)
    return replace(syntax, children=tuple(children)), tuple(roots)


def parse_expression_fragment(
    text: str,
    *,
    source: SourceIndex,
    origin: SourceOrigin,
    start: SourcePosition,
    revision: str = "",
    masked: bool = False,
) -> TolerantParseResult:
    """Parse an expression at its actual position in the enclosing document.

    :param text: Original expression or its width-preserving configuration mask.
    :param source: Complete document index shared by all fragments.
    :param origin: Source identity of the document.
    :param start: Document coordinates of the expression's first character.
    :param revision: Host document revision.
    :param masked: Whether diagnostics must suppress expression details.
    :returns: Editor syntax, original tokens and detached syntax issues.
    """
    source_tokens, eof, lexical, rejected = scan_editable_tokens(
        text, source, origin, start, revision
    )
    stream = (*source_tokens.tokens, eof)
    span = replace(eof.span, start=start)
    strict: LclAstNode | None = None
    failures: list[LclError] = list(lexical)
    if lexical:
        syntax, fragments = recover_lexical_regions(stream, lexical, span)
    else:
        try:
            strict = parse_tokens(list(stream))
        except LclError as error:
            failures.append(error)
            syntax, fragments = recover_expression(stream)
        else:
            syntax, fragments = project_expression(strict, {})
    if failures and source_tokens.field_streams:
        syntax, fragments = recover_fields(source_tokens, syntax, fragments, rejected)
    diagnostics = tuple(make_syntax_diagnostic(error, span, masked=masked) for error in failures)
    return build_parse_result(
        "expression",
        source_tokens,
        syntax,
        find_incomplete_nodes(syntax),
        diagnostics,
        strict_expression=strict,
        fragments=fragments,
    )


@guard_failure(LclValidationError, LanguageErrorCode.E21_EXPRESSION_PARSING_NATIVE_FAILURE)
def parse_expression_tolerant(
    text: str,
    *,
    origin: SourceOrigin | None = None,
    version: LanguageVersion = LCL_V1,
    revision: str = "",
) -> TolerantParseResult:
    """Parse one editor revision with bounded recovery and no evaluation.

    :param text: Original Unicode expression, including any unfinished source.
    :param origin: Optional diagnostic origin. The default name is ``<string>``.
    :param version: Supported LCL grammar version.
    :param revision: Host-supplied document revision, independent of the grammar.
    :returns: Syntax, tokens, layout and diagnostics tied to this revision.
    :raises LclValidationError: If the source, origin, revision or version is invalid.
    """
    if version is not LCL_V1:
        raise LclValidationError(
            "unsupported LCL language version",
            code=LanguageErrorCode.E21_UNSUPPORTED_LCL_LANGUAGE_VERSION,
        )
    if type(revision) is not str:
        raise LclValidationError(
            "document revision must be text", code=GeneralErrorCode.E11_MESSAGE_TYPE
        )
    source = SourceIndex(text)
    start = source.get_position_at(0)
    selected = SourceOrigin(SourceName("<string>")) if origin is None else origin
    detach_diagnostic_span(SourceSpan(selected, start, start))
    return parse_expression_fragment(
        text, source=source, origin=selected, start=start, revision=revision
    )

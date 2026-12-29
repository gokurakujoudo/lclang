"""Configuration editor syntax with private evidence for static analysis.

Defines ``parse_config_tolerant``, ``ConfigSourceTokens``, ``ConfigFragment``,
``get_config_document``, ``get_config_fragments``, ``project_declaration``,
``recover_declaration``, ``parse_config_revision`` and ``reparse_config``.
"""

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

from lclang.config.config_document import (
    ConfigDeclaration,
    ConfigDefinition,
    ConfigDocument,
    ConfigImport,
)
from lclang.config.declaration_recovery import (
    get_assignment_target,
    get_editor_span,
    iter_editor_lines,
)
from lclang.config.document_parser import parse_declaration, select_config_origin
from lclang.config.logical_line import (
    CONFIG_LINE_BREAKS,
    ConfigSourceIndex,
    LogicalLine,
    mask_declaration_marker,
)
from lclang.error import (
    AnalysisDiagnostic,
    ConfigurationErrorCode,
    GeneralErrorCode,
    LclConfigError,
    LclValidationError,
)
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.error.verbose_diagnostic import internal_verbose_scope
from lclang.lang.ast import LclAstNode, LclJoinedString
from lclang.lang.common.source_location import SourceOrigin, SourceSnapshot, SourceSpan
from lclang.lang.engine.lexer.source_tokens import SourceTokens, scan_editable_tokens
from lclang.lang.engine.lexer.token_scanner import RECOVERY_LIMIT
from lclang.lang.engine.parser.syntax_node import (
    SyntaxNode,
    find_incomplete_nodes,
    project_expression,
)
from lclang.lang.engine.parser.tolerant_parse_result import (
    TolerantParseResult,
    build_parse_result,
    get_expression_fragments,
    get_source_tokens,
)
from lclang.lang.engine.parser.tolerant_parser import (
    make_syntax_diagnostic,
    parse_expression_fragment,
)


@guard_constructor(
    LclValidationError, ConfigurationErrorCode.E34_CONFIG_DOCUMENT_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class ConfigFragment:
    """Keep independently usable subexpressions of one rejected definition.

    :param name: Qualified name without a mask marker.
    :param span: Complete physical range of the original declaration.
    :param masked: Whether diagnostics must hide the definition's value.
    :param fragments: Strict subtrees in source order without any repair tokens.
    """

    name: str
    span: SourceSpan
    masked: bool
    fragments: tuple[LclAstNode, ...] = field(repr=False)


@guard_constructor(
    LclValidationError, ConfigurationErrorCode.E34_CONFIG_DOCUMENT_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True, kw_only=True)
class ConfigSourceTokens(SourceTokens):
    """Attach configuration evidence to a single document's private token view.

    :param document: Only declarations accepted by the strict grammar.
    :param fragments: Partial definitions kept separately from valid declarations.
    """

    document: ConfigDocument = field(repr=False)
    fragments: tuple[ConfigFragment, ...] = field(repr=False)


def get_config_document(result: TolerantParseResult) -> ConfigDocument:
    """Read the accepted declarations of a parsed configuration.

    :param result: Result of ``parse_config_tolerant``.
    :returns: Ordered document with contiguous ordinals for accepted declarations.
    """
    return cast(ConfigSourceTokens, get_source_tokens(result)).document


def get_config_fragments(result: TolerantParseResult) -> tuple[ConfigFragment, ...]:
    """Read partial right-hand sides for semantic analysis.

    :param result: Result of ``parse_config_tolerant``.
    :returns: Damaged definitions with reliable names in physical source order.
    """
    return cast(ConfigSourceTokens, get_source_tokens(result)).fragments


def project_declaration(item: ConfigDeclaration | int, span: SourceSpan) -> SyntaxNode:
    """Describe a successfully parsed declaration without exposing the original AST.

    :param item: Accepted metadata, definition or file introduction.
    :param span: Declaration excluding its last physical line break.
    :returns: Editor declaration and any expression children.
    """
    if isinstance(item, int):
        return SyntaxNode("version", span)
    if isinstance(item, ConfigDefinition):
        return SyntaxNode("definition", span, (project_expression(item.expression, {})[0],))
    children = (
        (project_expression(item.target, {})[0],)
        if isinstance(item.target, LclJoinedString)
        else ()
    )
    return SyntaxNode("import" if isinstance(item, ConfigImport) else "using", span, children)


def recover_declaration(
    line: LogicalLine,
    source: ConfigSourceIndex,
    span: SourceSpan,
    target: str | None,
    masked: bool,
    fragments: list[ConfigFragment],
) -> SyntaxNode:
    """Recover the expression only when a valid header identifies its owner.

    :param line: Rejected declaration with width-preserving comment masks.
    :param source: Index for the complete draft.
    :param span: Declaration range presented to cursor queries.
    :param target: Reliable binding name or incomplete field prefix.
    :param masked: Whether to hide details of this expression.
    :param fragments: Destination for usable right-hand subtrees.
    :returns: Editor syntax with an explicit indication of the missing part.
    """
    if target is None:
        return SyntaxNode("error_declaration", span, expected=("declaration",))
    header, colon, text = line.text.partition(":")
    if not colon:
        return SyntaxNode(
            "incomplete_definition", span, expected=("identifier" if target.endswith(".") else ":",)
        )
    start = source.get_position_at(line.start.offset + len(header) + 1)
    parsed = parse_expression_fragment(
        text.rstrip(CONFIG_LINE_BREAKS),
        source=source,
        origin=span.origin,
        start=start,
        masked=masked,
    )
    fragments.append(ConfigFragment(target, line.span, masked, get_expression_fragments(parsed)))
    return SyntaxNode("incomplete_definition", span, (parsed.document,), ("expression",))


@guard_failure(LclValidationError, ConfigurationErrorCode.E11_CONFIG_PARSING_NATIVE_FAILURE)
def parse_config_tolerant(
    text: str,
    *,
    source_name: str = "<memory>",
    source_path: str | Path | None = None,
    revision: str = "",
) -> TolerantParseResult:
    """Read a configuration draft without resolving files or evaluating expressions.

    :param text: Complete original draft, including incomplete statements.
    :param source_name: Nonempty diagnostic name.
    :param source_path: Optional logical path for file magic, normalized lexically.
    :param revision: Host revision of this draft.
    :returns: Independent editor syntax and diagnostics for a single revision.
    :raises LclValidationError: If an argument has the wrong type or an invalid value.
    """
    origin = select_config_origin(text, source_name, source_path, editing=True)
    if type(revision) is not str:
        raise LclValidationError(
            "document revision must be text", code=GeneralErrorCode.E11_MESSAGE_TYPE
        )
    return parse_config_revision(ConfigSourceIndex(text), origin, revision)


def reparse_config(original: TolerantParseResult) -> TolerantParseResult:
    """Create fresh declarations for another introduction of the same revision.

    :param original: First accepted configuration syntax from this import graph.
    :returns: Independent tree and diagnostics sharing only immutable lexical data.
    """
    tokens = cast(ConfigSourceTokens, get_source_tokens(original))
    return parse_config_revision(
        cast(ConfigSourceIndex, tokens.source), tokens.origin, tokens.revision, tokens
    )


def parse_config_revision(
    source: ConfigSourceIndex,
    origin: SourceOrigin,
    revision: str,
    previous: ConfigSourceTokens | None = None,
) -> TolerantParseResult:
    """Parse each declaration with independent semantic nodes for this occurrence.

    :param source: Coordinate index for the complete original text.
    :param origin: Physical or logical origin for all source ranges.
    :param revision: Version assigned by the host.
    :param previous: Token view from this exact source, origin and revision.
    :returns: Fresh syntax for a single introduction.
    """
    text = source.text
    snapshot = SourceSnapshot(text, source.get_position_at(0))
    extent = SourceSpan(
        origin, snapshot.start, source.get_position_at(len(text)), snapshot=snapshot
    )
    comments: list[tuple[int, int]] = []
    views: list[SourceTokens] = []
    nodes: list[SyntaxNode] = []
    declarations: list[ConfigDeclaration] = []
    fragments: list[ConfigFragment] = []
    failures: list[AnalysisDiagnostic] = []
    assignments: list[tuple[SourceSpan, str]] = []
    version = 1
    with internal_verbose_scope(None):
        for line, failure in iter_editor_lines(source, origin, comments):
            span = get_editor_span(line, source)
            target = get_assignment_target(line.text)
            if target is not None:
                assignments.append((span, target))
            if previous is None:
                # A truncated f-string may extend its last field to the lexer's EOF.
                # Stop the editor stream before the declaration's final separator.
                lexical = scan_editable_tokens(
                    mask_declaration_marker(line.text[: span.end.offset - line.start.offset]),
                    source,
                    origin,
                    line.start,
                    revision,
                    line_breaks=CONFIG_LINE_BREAKS,
                )[0]
                views.append(lexical)
            try:
                if failure is not None:
                    raise failure
                item = parse_declaration(line, len(declarations), first=not nodes, editing=True)
            except LclConfigError as error:
                masked = line.text.partition(":")[0].rstrip().endswith("!")
                if len(failures) < RECOVERY_LIMIT:
                    failures.append(make_syntax_diagnostic(error, span, masked=masked))
                node = recover_declaration(line, source, span, target, masked, fragments)
            else:
                node = project_declaration(item, span)
                if isinstance(item, int):
                    version = item
                else:
                    declarations.append(item)
            nodes.append(node)
    document = ConfigDocument(origin, version, tuple(declarations))
    if previous is not None:
        tokens = replace(previous, document=document, fragments=tuple(fragments))
    else:
        breaks = re.finditer(rf"\r\n|[{re.escape(CONFIG_LINE_BREAKS)}]", text)
        tokens = ConfigSourceTokens(
            origin,
            revision,
            source,
            tuple(t for view in views for t in view.tokens),
            tuple(t for view in views for t in view.field_tokens),
            tuple(
                SourceSpan(
                    origin, source.get_position_at(a), source.get_position_at(b), snapshot=snapshot
                )
                for a, b in comments
            ),
            tuple(
                SourceSpan(
                    origin,
                    source.get_position_at(m.start()),
                    source.get_position_at(m.end()),
                    snapshot=snapshot,
                )
                for m in breaks
            ),
            tuple(stream for view in views for stream in view.field_streams),
            document=document,
            fragments=tuple(fragments),
        )
    root = SyntaxNode("config", extent, tuple(nodes))
    return build_parse_result(
        "config",
        tokens,
        root,
        find_incomplete_nodes(root),
        tuple(failures),
        assignments=tuple(assignments),
    )

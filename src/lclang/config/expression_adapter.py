"""Configuration-aware expression token adaptation and parsing.

Defines ``parse_config_expression``, ``adapt_magic_tokens``, ``replace_magic_nodes``,
``replace_magic_value``, ``scan_config_tokens``.
"""

from dataclasses import fields, replace
from pathlib import Path
from typing import cast

from lclang.config.logical_line import CONFIG_LINE_BREAKS, ConfigSourceIndex, mask_config_markers
from lclang.error import ConfigurationErrorCode, LclConfigError, LclSyntaxError
from lclang.error.configuration_exception import LclConfigSyntaxError
from lclang.error.operation_guard import guard_failure
from lclang.error.verbose_failure import trace_verbose_failure
from lclang.lang.ast import LclAstNode, LclConstant, LclName
from lclang.lang.common.source_location import SourceOrigin, SourcePosition, SourceSnapshot
from lclang.lang.engine.lexer import Token, TokenKind, scan_tokens
from lclang.lang.engine.lexer.source_tokens import SourceTokens, scan_source_tokens
from lclang.lang.engine.parser.parse_tracing import trace_parse_result
from lclang.lang.engine.parser.pratt_parser import parse_tokens


def scan_config_tokens(text: str, *, origin: SourceOrigin, revision: str = "") -> SourceTokens:
    """Retain names, layout and unexpanded file magic from a configuration document.

    :param text: Complete original configuration source.
    :param origin: Physical or synthetic source identity.
    :param revision: Host-supplied document revision.
    :returns: Source tokens with physical spans before expression adaptation.
    :raises LclSyntaxError: If the source contains an invalid token.
    :raises LclConfigSyntaxError: If a continuation is empty or changes style.
    """
    masked, comments = mask_config_markers(text, origin)
    return scan_source_tokens(
        masked,
        origin=origin,
        revision=revision,
        source=ConfigSourceIndex(text),
        comment_offsets=tuple(comments),
        line_breaks=CONFIG_LINE_BREAKS,
    )


@guard_failure(
    LclConfigError, ConfigurationErrorCode.E15_CONFIG_EXPRESSION_ADAPTATION_NATIVE_FAILURE
)
def parse_config_expression(
    text: str,
    *,
    origin: SourceOrigin,
    start: SourcePosition,
    snapshot: SourceSnapshot | None = None,
    trace_result: bool = True,
    defer_magic: bool = False,
) -> LclAstNode:
    """Parse an expression with eager file-magic substitution.

    :param text: Position-preserving expression text.
    :param origin: Physical or synthetic source origin.
    :param start: Position of the expression text's first character.
    :param snapshot: Optional original physical source owning the expression.
    :param trace_result: Whether to print the ordinary parse event for this expression.
    :param defer_magic: Preserve file identifiers in pathless editor targets.
    :returns: Immutable semantic AST containing no file-magic references.
    :raises LclConfigSyntaxError: If syntax is invalid or magic lacks a path.

    .. note::
       Token replacement preserves each magic identifier's original span.
    """
    try:
        tokens = scan_tokens(text, origin=origin, start=start, snapshot=snapshot)
        adapted = tokens if defer_magic else adapt_magic_tokens(tokens, origin.path)
        parsed = parse_tokens(adapted)
        result = parsed if defer_magic else replace_magic_nodes(parsed, origin.path)
    except LclConfigSyntaxError as error:
        trace_verbose_failure(
            error, "configuration expression", phase="parsing configuration source", stage="parse"
        )
        raise
    except LclSyntaxError as error:
        converted = LclConfigSyntaxError(
            error.message,
            span=error.span,
            code=error.code,
            related_locations=error.related_locations,
        )
        converted.verbose_failure_id = error.verbose_failure_id
        trace_verbose_failure(
            converted,
            "configuration expression",
            phase="parsing configuration source",
            stage="parse",
        )
        raise converted from error
    if trace_result:
        trace_parse_result(text, result)
    return result


@guard_failure(
    LclConfigError, ConfigurationErrorCode.E15_CONFIG_EXPRESSION_ADAPTATION_NATIVE_FAILURE
)
def adapt_magic_tokens(tokens: list[Token], path: Path | None) -> list[Token]:
    """Replace standalone file-magic identifiers with string tokens.

    :param tokens: Source-aware expression tokens.
    :param path: Canonical physical source path, when available.
    :returns: Fresh token list with eager magic constants.
    :raises LclConfigSyntaxError: If magic occurs for a pathless source.

    .. note::
       String and comment contents are already literal tokens and remain unchanged.
    """
    values = (
        None
        if path is None
        else {
            "__file__": str(path),
            "__dir__": str(path.parent),
        }
    )
    output: list[Token] = []
    for token in tokens:
        if token.kind is TokenKind.IDENTIFIER and token.lexeme in {"__file__", "__dir__"}:
            if values is None:
                raise LclConfigSyntaxError(
                    "file magic requires a physical source path",
                    span=token.span,
                    code=ConfigurationErrorCode.E15_FILE_MAGIC_REQUIRES_A_PHYSICAL_SOURCE_PATH,
                )
            output.append(Token(TokenKind.STRING, token.lexeme, token.span, values[token.lexeme]))
        else:
            output.append(token)
    return output


@guard_failure(
    LclConfigError, ConfigurationErrorCode.E15_CONFIG_EXPRESSION_ADAPTATION_NATIVE_FAILURE
)
def replace_magic_nodes(node: LclAstNode, path: Path | None) -> LclAstNode:
    """Replace magic references nested inside semantic f-string fields.

    :param node: Parsed immutable AST node.
    :param path: Canonical physical source path, when available.
    :returns: Equivalent AST with every remaining magic reference constantized.
    :raises LclConfigSyntaxError: If pathless source contains nested magic.

    .. note::
       The generic frozen-dataclass traversal also covers future AST families.
    """
    if isinstance(node, LclName) and str(node.identifier) in {"__file__", "__dir__"}:
        if path is None:
            raise LclConfigSyntaxError(
                "file magic requires a physical source path",
                span=node.span,
                code=ConfigurationErrorCode.E15_FILE_MAGIC_REQUIRES_A_PHYSICAL_SOURCE_PATH,
            )
        value = str(path) if str(node.identifier) == "__file__" else str(path.parent)
        return LclConstant(value, span=node.span)
    changes: dict[str, object] = {}
    for item in fields(node):
        if item.name == "span":
            continue
        original = getattr(node, item.name)
        transformed = replace_magic_value(original, path)
        if transformed is not original:
            changes[item.name] = transformed
    return node if not changes else replace(node, **changes)  # type: ignore[arg-type]


@guard_failure(
    LclConfigError, ConfigurationErrorCode.E15_CONFIG_EXPRESSION_ADAPTATION_NATIVE_FAILURE
)
def replace_magic_value(value: object, path: Path | None) -> object:
    """Transform an AST-valued field or immutable child tuple.

    :param value: Candidate dataclass field value.
    :param path: Canonical physical source path, when available.
    :returns: Original scalar or transformed immutable AST structure.

    .. note::
       Binding metadata is scalar and remains untouched.
    """
    if isinstance(value, LclAstNode):
        return replace_magic_nodes(value, path)
    if isinstance(value, tuple):
        items = cast(tuple[object, ...], value)
        transformed = tuple(replace_magic_value(item, path) for item in items)
        unchanged = all(left is right for left, right in zip(items, transformed, strict=True))
        return items if unchanged else transformed
    return value

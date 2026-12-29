"""Binding-power parser for unary and binary LCL expressions.

Defines ``InternalPrattParser``, ``parse_expression``, ``parse_tokens``.
"""

from __future__ import annotations

from lclang.error import LanguageErrorCode, LclSyntaxError
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.error.verbose_failure import trace_verbose_failure
from lclang.lang.ast import LclAstNode, LclBinary, LclTuple, LclUnary
from lclang.lang.ast.operator_nodes import BinaryOperator, UnaryOperator
from lclang.lang.common.binding_declaration import get_override_marker, is_frame_proxy
from lclang.lang.common.language_version import LCL_V1, LanguageVersion
from lclang.lang.common.source_location import SourceOrigin, merge_source_spans
from lclang.lang.engine.lexer import Token, TokenKind, scan_tokens
from lclang.lang.engine.operator_precedence import (
    BINARY_PRECEDENCE,
    RIGHT_ASSOCIATIVE,
    UNARY_PRECEDENCE,
)
from lclang.lang.engine.parser.atom_parser import parse_atom
from lclang.lang.engine.parser.control_form_parser import InternalControlFormParser
from lclang.lang.engine.parser.delimiter_matching import attach_opening_location
from lclang.lang.engine.parser.function_error_parser import InternalFormParser
from lclang.lang.engine.parser.logical_parser import InternalLogicalParser
from lclang.lang.engine.parser.parse_tracing import trace_parse_result
from lclang.lang.engine.parser.primary_parser import InternalPrimaryParser
from lclang.lang.engine.parser.token_stream import TokenStream
from lclang.lang.engine.printer import to_source

# Map unitless lexer tokens to the LCL arithmetic operators. The token position
# distinguishes prefix signs from the same spellings used between operands.
_BINARY = {
    TokenKind.PIPE: BinaryOperator.BIT_OR,
    TokenKind.CARET: BinaryOperator.BIT_XOR,
    TokenKind.AMPERSAND: BinaryOperator.BIT_AND,
    TokenKind.LEFT_SHIFT: BinaryOperator.LEFT_SHIFT,
    TokenKind.RIGHT_SHIFT: BinaryOperator.RIGHT_SHIFT,
    TokenKind.PLUS: BinaryOperator.ADD,
    TokenKind.MINUS: BinaryOperator.SUBTRACT,
    TokenKind.STAR: BinaryOperator.MULTIPLY,
    TokenKind.AT: BinaryOperator.MATRIX_MULTIPLY,
    TokenKind.SLASH: BinaryOperator.TRUE_DIVIDE,
    TokenKind.DOUBLE_SLASH: BinaryOperator.FLOOR_DIVIDE,
    TokenKind.PERCENT: BinaryOperator.MODULO,
    TokenKind.DOUBLE_STAR: BinaryOperator.POWER,
}
_UNARY = {
    TokenKind.PLUS: UnaryOperator.POSITIVE,
    TokenKind.MINUS: UnaryOperator.NEGATIVE,
    TokenKind.TILDE: UnaryOperator.INVERT,
}


@guard_constructor(LclValidationError, LanguageErrorCode.E21_EXPRESSION_PARSING_NATIVE_FAILURE)
class InternalPrattParser:
    """Coordinate recursive-descent forms with binding-power parsing.

    .. note::
       The parser owns one token stream and passes its methods as callbacks so
       nested forms share the same precedence and delimiter state.
    """

    def __init__(self, stream: TokenStream) -> None:
        """Bind the token stream used by the expression parser.

        :param stream: Token stream containing the expression and EOF marker.
        :returns: ``None``.

        .. note::
           The stream is consumed in place by all nested parser callbacks.
        """
        self.stream = stream

    @guard_failure(LclSyntaxError, LanguageErrorCode.E21_EXPRESSION_PARSING_NATIVE_FAILURE)
    def parse(self) -> LclAstNode:
        """Parse one complete expression and reject trailing input.

        :returns: Immutable AST root, including a tuple node for top-level
           comma-separated expressions.
        :raises LclSyntaxError: If input remains after the parsed expression.

        .. note::
           Top-level commas are handled after complete-expression parsing so
           each tuple element may contain any supported form.
        """
        node = self.parse_complete()
        if self.stream.match(TokenKind.COMMA) is not None:
            elements = [node]
            while self.stream.current.kind is not TokenKind.EOF:
                elements.append(self.parse_complete())
                if self.stream.match(TokenKind.COMMA) is None:
                    break
            node = LclTuple(
                tuple(elements),
                span=merge_source_spans(elements[0].span, elements[-1].span),
            )
        if self.stream.current.kind is not TokenKind.EOF:
            raise LclSyntaxError(
                "unexpected trailing token",
                span=self.stream.current.span,
                code=LanguageErrorCode.E21_UNEXPECTED_TRAILING_TOKEN,
            )
        return node

    def parse_complete(self) -> LclAstNode:
        """Parse control forms, ordinary forms, or logical expressions.

        :returns: Complete-expression AST node at the current stream position.

        .. note::
           Control and function-like forms are tried before logical parsing so
           their keywords remain available to the dedicated form parsers.
        """
        control = InternalControlFormParser(
            self.stream,
            self.parse_complete,
            self.parse_nonconditional,
        ).parse()
        if control is not None:
            return control
        form = InternalFormParser(
            self.stream,
            self.parse_complete,
            self.parse_nonconditional,
        ).parse()
        if form is not None:
            return form
        return InternalLogicalParser(
            self.stream, self.parse_arithmetic, allow_conditional=True
        ).parse()

    def parse_nonconditional(self) -> LclAstNode:
        """Parse a logical expression while excluding conditional syntax.

        :returns: Nonconditional logical or arithmetic AST node.

        .. note::
           This boundary is used by defaults, matchers, and comprehension
           clauses that must leave a trailing conditional token to their owner.
        """
        return InternalLogicalParser(
            self.stream,
            self.parse_arithmetic,
            allow_conditional=False,
        ).parse()

    def parse_arithmetic(self, minimum: int = 0) -> LclAstNode:
        """Parse unary and binary expressions at a binding-power threshold.

        :param minimum: Lowest left binding power accepted at this recursion
           level.
        :returns: AST node for the parsed unary, primary, or binary expression.

        .. note::
           Right binding powers determine associativity, while unary operands
           recurse at the language's fixed unary precedence.
        """
        token = self.stream.current
        left: LclAstNode
        if token.kind in _UNARY:
            self.stream.advance()
            operand = self.parse_arithmetic(UNARY_PRECEDENCE)
            left = LclUnary(
                operator=_UNARY[token.kind],
                operand=operand,
                span=merge_source_spans(token.span, operand.span),
            )
        else:
            left = parse_atom(
                self.stream,
                self.parse_complete,
                self.parse_nonconditional,
            )
            left = InternalPrimaryParser(self.stream, self.parse_complete).parse(left)
        while self.stream.current.kind in _BINARY:
            operator = _BINARY[self.stream.current.kind]
            left_bp = BINARY_PRECEDENCE[operator]
            if left_bp < minimum:
                break
            self.stream.advance()
            right_bp = left_bp if operator in RIGHT_ASSOCIATIVE else left_bp + 1
            right = self.parse_arithmetic(right_bp)
            left = LclBinary(
                left=left,
                operator=operator,
                right=right,
                span=merge_source_spans(left.span, right.span),
            )
        return left


@guard_failure(LclSyntaxError, LanguageErrorCode.E21_EXPRESSION_PARSING_NATIVE_FAILURE)
def parse_expression(
    text: str,
    *,
    origin: SourceOrigin | None = None,
    version: LanguageVersion = LCL_V1,
) -> LclAstNode:
    """Parse one complete LCL expression using the selected grammar version.

    :param text: Complete expression source.
    :param origin: Optional diagnostic source origin.
    :param version: Independent LCL grammar version.
    :returns: Immutable custom AST root spanning the parsed expression.
    :raises LclValidationError: If *version* is unsupported.
    :raises LclSyntaxError: If *text* is empty, malformed, or has trailing input.

    .. note::
       Physical newline tokens are separators; no Python AST or execution is used.
    """
    try:
        node = parse_tokens(scan_tokens(text, origin=origin), version=version)
    except BaseException as error:
        trace_verbose_failure(error, "expression", phase="parsing expression source", stage="parse")
        raise
    trace_parse_result(text, node)
    return node


@guard_failure(LclSyntaxError, LanguageErrorCode.E21_EXPRESSION_PARSING_NATIVE_FAILURE)
def parse_tokens(
    tokens: list[Token],
    *,
    version: LanguageVersion = LCL_V1,
) -> LclAstNode:
    """Parse one complete pre-scanned LCL token sequence.

    :param tokens: Source-aware tokens ending with EOF.
    :param version: Independent LCL grammar version.
    :returns: Immutable custom AST root.
    :raises LclValidationError: If *version* is unsupported or tokens omit EOF.
    :raises LclSyntaxError: If the token sequence is malformed.

    .. note::
       Configuration parsing uses this boundary to replace magic identifiers
       with literal tokens without changing the standalone expression API.
    """
    if version is not LCL_V1:
        raise LclValidationError(
            f"unsupported LCL language version: {version}",
            code=LanguageErrorCode.E21_UNSUPPORTED_LCL_LANGUAGE_VERSION,
        )
    stream = TokenStream(tokens)
    try:
        node = InternalPrattParser(stream).parse()
    except LclSyntaxError as error:
        attach_opening_location(error, stream)
        raise
    markers = tuple(
        item for item in node.walk() if is_frame_proxy(item) or get_override_marker(item)
    )
    if markers and not (is_frame_proxy(node) or get_override_marker(node)):
        raise LclSyntaxError(
            f"{to_source(markers[0])} must be a complete expression",
            span=markers[0].span,
            code=LanguageErrorCode.E21_ARGUMENT_MUST_BE_A_COMPLETE_EXPRESSION,
        )
    return node

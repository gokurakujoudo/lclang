"""Implicit line breaks in configuration expressions.

Defines ``starts_definition``, ``continues_expression`` and the delimiter and operator tables.
"""

from lclang.error import LclSyntaxError, LclValidationError
from lclang.lang.common.binding_names import validate_qualified_name
from lclang.lang.engine.lexer import TokenKind, scan_tokens
from lclang.utils.binding_mask import split_masked_name

# These unitless LCL token kinds pair open delimiters with their expected closers.
# A mismatch ends the scan so the expression parser can diagnose that closer.
CLOSERS = {
    TokenKind.LPAREN: TokenKind.RPAREN,
    TokenKind.LBRACKET: TokenKind.RBRACKET,
    TokenKind.LBRACE: TokenKind.RBRACE,
}

# Unitless V1 operator spellings require a following operand, name or function body.
# The tuple also lets ordinary scalar definitions bypass the extra lexical scan.
CONTINUATION_OPERATORS = (
    "+",
    "-",
    "*",
    "**",
    "/",
    "//",
    "%",
    "@",
    "<<",
    ">>",
    "&",
    "^",
    "|",
    "~",
    "<",
    "<=",
    ">",
    ">=",
    "==",
    "!=",
    "in",
    "is",
    "and",
    "or",
    "not",
    "if",
    "else",
    "??",
    ".",
    "?.",
    "->",
)


def starts_definition(text: str, *, nested: bool = False) -> bool:
    """Check a definition header without parsing its potentially incomplete value.

    :param text: One physical line, possibly indented or masked.
    :param nested: Inside delimiters, allow ordinary dictionary keys. A masked
        header cannot be a key and must stay out of the preceding diagnostic.
    :returns: Whether a valid binding name starts a separate definition.
    """
    head, separator, _ = text.partition(":")
    if not separator:
        return False
    try:
        name, masked = split_masked_name(head.strip(" \t\f"))
        validate_qualified_name(name)
    except LclValidationError:
        return False
    return not name.startswith("__") and (not nested or masked)


def continues_expression(fragment: str, closers: list[TokenKind]) -> bool:
    """Scan one fragment and update the current definition's open delimiters.

    The lexer distinguishes a final attribute dot from a decimal point and
    ignores punctuation inside literals. Leave lexical failures to the full
    expression parser so its source offsets, masking and diagnostics survive.

    :param fragment: Expression text on this line without a newline or marker.
    :param closers: Expected closing tokens in nesting order, updated in place.
    :returns: Whether this fragment can continue without a backslash.
    """
    if (
        not closers
        and not fragment.rstrip().endswith(CONTINUATION_OPERATORS)
        and not any(opener in fragment for opener in CLOSERS)
    ):
        return False
    try:
        tokens = scan_tokens(fragment)
    except LclSyntaxError:
        return False
    for token in tokens:
        if token.kind in CLOSERS:
            closers.append(CLOSERS[token.kind])
        elif token.kind in CLOSERS.values() and (not closers or closers.pop() != token.kind):
            return False
    # The lexer always appends EOF after the last code token.
    return bool(closers) or tokens[-2].kind in CONTINUATION_OPERATORS

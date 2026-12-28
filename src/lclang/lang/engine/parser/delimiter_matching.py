"""Opening delimiter evidence for failed expression parses.

Defines ``attach_opening_location``.
"""

from lclang.error import LanguageErrorCode, LclSyntaxError
from lclang.lang.engine.lexer.token import CLOSERS, Token, TokenKind, build_opening_location
from lclang.lang.engine.parser.token_stream import TokenStream


def attach_opening_location(error: LclSyntaxError, stream: TokenStream) -> None:
    """Find the innermost open delimiter at the parser's failure point.

    :param error: Original failure, retaining its code and primary range.
    :param stream: Parser cursor at the first rejected token.

    Only a failed parse pays for matching the consumed tokens. A field error
    already belongs to its own token stream. A correctly paired closer can
    still follow a missing operand, which does not require a delimiter hint.
    """
    current = stream.current
    if error.span != current.span:
        return
    if (
        current.kind is not TokenKind.EOF
        and current.kind not in CLOSERS.values()
        and error.code != LanguageErrorCode.E21_EXPECTED_CLOSER
    ):
        return
    openings: list[Token] = []
    for token in stream.get_consumed_tokens():
        if token.kind in CLOSERS:
            openings.append(token)
        elif token.kind in CLOSERS.values():
            openings.pop()
    if openings and CLOSERS[openings[-1].kind] is not current.kind:
        opening = openings[-1]
        error.related_locations = (build_opening_location(opening.kind, opening.span),)

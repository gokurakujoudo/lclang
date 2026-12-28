"""Typed editor results for a single cursor position.

Defines ``SignatureHelp``, ``AnalysisContext`` and ``Completion``.
"""

from dataclasses import dataclass

from lclang.lang.analysis.symbols import Symbol
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.parser.syntax_context import SyntaxContext
from lclang.lang.types import CallableSignature, TypeDescriptor


@dataclass(frozen=True, slots=True)
class SignatureHelp:
    """Describe the enclosing call, including unfinished arguments.

    :param signatures: Candidate signatures in declaration order.
    :param active_signature: Zero-based preferred candidate, or None when ambiguous.
    :param argument_index: Zero-based source slot, including unpacking arguments.
    :param keyword_name: Label of the current keyword argument, if present.
    """

    signatures: tuple[CallableSignature, ...]
    active_signature: int | None
    argument_index: int | None
    keyword_name: str | None


@dataclass(frozen=True, slots=True)
class AnalysisContext:
    """Join the syntax at a cursor with its available static types.

    :param syntax: Original receiver, call, keyword and replacement ranges.
    :param receiver_type: Type before a member access, when present.
    :param expected_type: Type required by the enclosing parameter or field.
    :param visible_symbols: Visible root bindings after lexical shadowing.
    :param signature: Available signature information for the innermost call.
    """

    syntax: SyntaxContext
    receiver_type: TypeDescriptor | None
    expected_type: TypeDescriptor | None
    visible_symbols: tuple[Symbol, ...]
    signature: SignatureHelp | None


@dataclass(frozen=True, slots=True)
class Completion:
    """Offer an edit to the original source revision.

    :param label: Text to display in the candidate list.
    :param kind: Symbol, member, field, value or keyword category.
    :param insert_text: LCL text that replaces the specified range.
    :param description: Public help text supplied by the declaration.
    :param replacement_span: Identifier range or empty insertion point.
    :param type: Type of the inserted expression or expected argument.
    """

    label: str
    kind: str
    insert_text: str
    description: str
    replacement_span: SourceSpan
    type: TypeDescriptor | None

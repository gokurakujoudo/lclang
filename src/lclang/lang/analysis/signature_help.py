"""Select signatures for finished calls and unfinished argument lists.

Defines ``CallHints``, ``get_slots``, ``get_parameter``, ``accepts_prefix``,
``get_call_hints`` and ``collect_hints``.
"""

from dataclasses import dataclass, replace

from lclang.lang.analysis.analysis_context import SignatureHelp
from lclang.lang.analysis.generic_inference import specialize_receiver
from lclang.lang.analysis.query_index import BoundCall, QueryIndex, Slot, get_range
from lclang.lang.analysis.type_compatibility import get_alternatives, make_union
from lclang.lang.analysis.type_matching import accepts_type, matches_literal
from lclang.lang.engine.parser.syntax_context import SyntaxContext
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor


@dataclass(frozen=True, slots=True)
class CallHints:
    """Combine the active call with suggestions that still fit its parameters.

    :param signature: Display signatures in declaration order.
    :param expected: Accepted types at the current argument.
    :param keywords: Unused parameters that may be supplied by name.
    """

    signature: SignatureHelp | None = None
    expected: TypeDescriptor | None = None
    keywords: tuple[ParameterSpec, ...] = ()


def get_slots(index: QueryIndex, context: SyntaxContext, text: str) -> tuple[tuple[Slot, ...], int]:
    """Identify labelled arguments within the parser's original argument ranges.

    :param index: Complete operands of known star arguments.
    :param context: Enclosing call and its top-level argument ranges.
    :param text: Source revision used by the parser.
    :returns: Value ranges, labels and the active index after static expansion.
    """
    active = context.argument_index or 0
    slots: list[Slot] = []
    for ordinal, span in enumerate(context.argument_spans):
        start, end = get_range(span)
        source = text[start:end]
        label, separator, value = source.partition("=")
        key: str | None = None
        if source.startswith("*"):
            key = "**" if source.startswith("**") else "*"
            start = end - len(source[len(key) :].lstrip())
            expanded = index.spreads.get((start, end))
            if expanded is not None and ordinal != context.argument_index:
                if ordinal < (context.argument_index or 0):
                    active += len(expanded) - 1
                slots.extend(expanded)
                continue
        elif separator and not value.startswith("=") and label.strip() in context.supplied_keywords:
            key = label.strip()
            start = end - len(value.lstrip())
        slots.append(((start, end), key))
    return tuple(slots), active


def get_parameter(
    signature: CallableSignature, number: int, keyword: str | None
) -> ParameterSpec | None:
    """Project one cursor slot onto positional, keyword or variadic parameters.

    :param signature: Candidate overload.
    :param number: Number of positional arguments preceding the current one.
    :param keyword: Explicit label, if present.
    :returns: A compatible parameter or None for a surplus argument.
    """
    for parameter in signature.parameters:
        if keyword is not None:
            if parameter.kind == "var_keyword" or (
                parameter.kind in ("positional_or_keyword", "keyword_only")
                and parameter.name == keyword
            ):
                return parameter
        elif parameter.kind == "var_positional":
            return parameter
        elif parameter.kind.startswith("positional"):
            if not number:
                return parameter
            number -= 1
    return None


def accepts_prefix(
    index: QueryIndex,
    signature: CallableSignature,
    slots: tuple[Slot, ...],
    context: SyntaxContext,
) -> bool:
    """Reject only definite conflicts outside the active argument.

    :param index: Frozen expression evidence.
    :param signature: One possible overload.
    :param slots: Parsed argument ranges and labels.
    :param context: Current call and partially entered argument.
    :returns: Whether this overload still fits the known arguments.
    """
    for number, (location, keyword) in enumerate(slots):
        if keyword in ("*", "**"):
            return True
        parameter = get_parameter(signature, number, keyword)
        if number == context.argument_index:
            if context.keyword_name and parameter is None:
                return False
            continue
        if parameter is None:
            return False
        actual = index.types.get(location)
        if (
            actual
            and not accepts_type(actual, parameter.type, index.declarations)
            and not any(
                matches_literal(index.literals.get(location, ...), option)
                for option in get_alternatives(parameter.type)
            )
        ):
            return False
    return True


def get_call_hints(index: QueryIndex, context: SyntaxContext, text: str) -> CallHints:
    """Use resolved signatures if present and fall back to the recovered callee.

    :param index: Semantic evidence for this document.
    :param context: Parser context at the cursor.
    :param text: Text matching the context.
    :returns: Candidate overloads, expected argument type and available keywords.
    """
    if context.call_span is None or context.callee_span is None:
        return CallHints()
    bound = index.calls.get(get_range(context.call_span))
    if bound:
        signatures = bound.signatures
    else:
        callee = index.types.get(get_range(context.callee_span))
        if callee is None:
            return CallHints()
        signatures = tuple(s for t in get_alternatives(callee) for s in t.signatures)
    if not signatures:
        return CallHints()
    slots, active_slot = get_slots(index, context, text)
    if bound is None:
        signatures = tuple(
            specialize_receiver(
                sig,
                (
                    (get_parameter(sig, number, key), index.types.get(location))
                    for number, (location, key) in enumerate(slots)
                ),
                index.declarations,
            )
            for sig in signatures
        )
    adjusted = replace(context, argument_index=active_slot)
    candidates = (
        bound.matches
        if bound and bound.matches
        else tuple(
            i for i, sig in enumerate(signatures) if accepts_prefix(index, sig, slots, adjusted)
        )
    )
    choices = candidates or tuple(range(len(signatures)))
    active = choices[0] if len(choices) == 1 else None
    help_info = SignatureHelp(signatures, active, context.argument_index, context.keyword_name)
    return collect_hints(help_info, choices, bound, slots, adjusted)


def collect_hints(
    help_info: SignatureHelp,
    choices: tuple[int, ...],
    bound: BoundCall | None,
    slots: tuple[Slot, ...],
    context: SyntaxContext,
) -> CallHints:
    """Exclude supplied keywords and account for parameters filled positionally.

    :param help_info: Signatures selected for display.
    :param choices: Indices of the viable signatures.
    :param bound: Recorded arguments when the call was complete.
    :param slots: Physical argument slots.
    :param context: Current source argument and label.
    :returns: Combined parameter hints across the viable signatures.
    """
    active = context.argument_index or 0
    names: dict[str, ParameterSpec] = {}
    expected: list[TypeDescriptor] = []
    named_only = context.keyword_name is None and any(
        label not in (None, "*") for _, label in slots[:active]
    )
    for choice in choices:
        signature = help_info.signatures[choice]
        used = set(context.supplied_keywords)
        if bound and len(bound.matches) == 1:
            used.update(
                name for ordinal, name in bound.arguments if ordinal != help_info.argument_index
            )
        else:
            for ordinal, (_, keyword) in enumerate(slots):
                if keyword:
                    used.add(keyword)
                if ordinal != active and keyword is None:
                    supplied = get_parameter(signature, ordinal, None)
                    if supplied:
                        used.add(supplied.name)
        parameter = get_parameter(signature, active, context.keyword_name)
        if parameter is not None and not named_only:
            expected.append(parameter.type)
        if context.keyword_name is None:
            for candidate in signature.parameters:
                if (
                    candidate.kind in ("positional_or_keyword", "keyword_only")
                    and candidate.name not in used
                ):
                    if named_only:
                        expected.append(candidate.type)
                    previous = names.get(candidate.name)
                    names[candidate.name] = (
                        replace(previous, type=make_union((previous.type, candidate.type)))
                        if previous
                        else candidate
                    )
    return CallHints(help_info, make_union(expected) if expected else None, tuple(names.values()))

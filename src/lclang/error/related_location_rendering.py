"""Secondary coordinates for exception trees.

Defines ``render_related_locations``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from lclang.error.exception_base import LclError
from lclang.error.source_excerpt import render_source_location

if TYPE_CHECKING:
    from lclang.utils.text_tree import TextTree


def render_related_locations(error: LclError, *, masked: bool) -> list[TextTree]:
    """Render coordinate labels once without reading source text.

    :param error: Current failure, possibly wrapping the same locations.
    :param masked: Whether inherited redaction hides the location messages.
    :returns: Tree leaves for ranges not already supplied by the cause.
    """
    from lclang.utils.value_representation import safe_repr

    cause = error.__cause__
    inherited = cause.related_locations if isinstance(cause, LclError) else ()
    entries: list[TextTree] = []
    for location in error.related_locations:
        if location in inherited:
            continue
        label = render_source_location(location.span)
        if location.document_id is not None:
            label += f" (document {location.document_id})"
        message = safe_repr(location.message, renderer=str, masked=masked, max_length=None)
        entries.append((f"Related: {label} {message}", ()))
    return entries

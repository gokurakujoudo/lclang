"""Keep caller diagnostics separate from shared Frame snapshots.

Defines ``scope_binding_mask`` and ``scope_owner_observers``.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from copy import copy
from typing import TYPE_CHECKING

from lclang.error import LclError
from lclang.error.mask_scope import ACTIVE_MASKED_VALUE
from lclang.error.verbose_context import ACTIVE_VERBOSE_LOGGER
from lclang.error.verbose_diagnostic import internal_masked_scope
from lclang.lang.engine.evaluator.display_capture import (
    ACTIVE_DISPLAY_CAPTURE,
    ACTIVE_DISPLAY_REQUEST,
)
from lclang.lang.runtime.frame.binding_lookup import is_name_masked

if TYPE_CHECKING:
    from lclang.lang.runtime.frame.frame import Frame


@contextmanager
def scope_binding_mask(masked: bool) -> Generator[None]:
    """Protect this reader's traces and errors without changing a cached failure.

    :param masked: Whether the requesting hierarchy masks this name.
    :returns: A scope that restores the caller's previous mask.
    :raises LclError: If lookup fails, with a protected copy when required.
    """
    with internal_masked_scope(masked):
        try:
            yield
        except LclError as error:
            if not ACTIVE_MASKED_VALUE.get() or error.masked:
                raise
            protected = copy(error)
            protected.masked = True
            raise protected from protected.__cause__


@contextmanager
def scope_owner_observers(owner: Frame, name: str) -> Generator[None]:
    """Keep the first reader's stricter mask out of a shared definition task.

    The reader reports the masked outcome. The owner must keep its own policy
    for cached errors and functions, so it cannot emit details to that reader.

    :param owner: Frame that owns the definition and its cached snapshot.
    :param name: Name of the definition about to run.
    :returns: A scope that restores the reader's observers on exit.
    """
    if not ACTIVE_MASKED_VALUE.get() or is_name_masked(owner, name):
        yield
        return
    with (
        ACTIVE_VERBOSE_LOGGER.set(None),
        ACTIVE_DISPLAY_CAPTURE.set(None),
        ACTIVE_DISPLAY_REQUEST.set(None),
        ACTIVE_MASKED_VALUE.set(False),
    ):
        yield

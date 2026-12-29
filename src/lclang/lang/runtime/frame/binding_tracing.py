# Shared implementation modules intentionally access owner state.
# pyright: reportPrivateUsage=false

"""Frame lookup sources and cache publication diagnostics.

Defines ``describe_binding_execution``, ``trace_binding_value``, ``trace_binding_failure``,
``trace_cached_failure_publication``, ``trace_missing_binding``, ``render_binding_payload``.
"""

from typing import TYPE_CHECKING

from lclang.error.mask_scope import ACTIVE_MASKED_VALUE
from lclang.error.verbose_context import ACTIVE_VERBOSE_CONTEXT
from lclang.error.verbose_diagnostic import internal_verbose_enabled
from lclang.error.verbose_failure import trace_verbose_failure
from lclang.error.verbose_guard import guard_verbose_operation
from lclang.error.verbose_propagation import collect_verbose_failure_event
from lclang.error.verbose_records import emit_verbose_record
from lclang.lang.engine.evaluator.display_capture import (
    ACTIVE_DISPLAY_CAPTURE,
    render_display_value,
)
from lclang.lang.runtime.frame.binding_lookup import BindingSelection, is_name_masked
from lclang.lang.runtime.frame.cache_lifecycle import CachedFailure, CachedValue
from lclang.utils.value_representation import safe_repr

if TYPE_CHECKING:
    from lclang.lang.runtime.frame.frame import Frame

# Unitless existing source categories are translated only for human presentation.
SOURCE_LABELS = {
    "cached": "cache",
    "lcl-evaluated": "a new LCL evaluation",
    "shared-lcl-evaluation": "a shared LCL evaluation",
    "native-provided": "native input",
    "external-provided": "external input",
    "fallback": "the fallback",
}


def describe_binding_execution(selected: BindingSelection, name: str) -> str:
    """Describe committed and pending work without evaluating the binding.

    :param selected: Resolution already performed by the caller.
    :param name: Name used in that resolution.
    :returns: Short execution-source description.
    """
    owner = selected.owner
    if owner is None:
        return "missing binding"
    if selected.get_definition(name) is not None:
        entry = owner._cache.lookup(name)
        if isinstance(entry, CachedValue):
            return "cached value"
        if isinstance(entry, CachedFailure):
            return "cached failure"
        return (
            "shared evaluation"
            if owner._cache.tasks.find_task(name) is not None
            else "new evaluation"
        )
    return "native input" if owner.native_values else "external input"


@guard_verbose_operation
def trace_binding_value(frame: Frame, name: str, source: str, value: object) -> None:
    """Log an already-resolved Frame value with its observed source.

    :param frame: Selected binding owner or fallback requester.
    :param name: Actual binding name.
    :param source: Existing source category.
    :param value: Already-resolved result, never an additional evaluation.
    """
    if source != "lcl-evaluated" and internal_verbose_enabled():
        rendered = render_binding_payload(frame, name, value)
        evaluation_id = ACTIVE_VERBOSE_CONTEXT.get().evaluation_id
        identity = "" if evaluation_id is None else f" (evaluation {evaluation_id})"
        emit_verbose_record(
            "lookup",
            f'Read {name} from {SOURCE_LABELS[source]} in Frame "{frame.frame_id}": '
            f"{rendered}{identity}",
        )


def render_binding_payload(frame: Frame, name: str, value: object) -> str:
    """Use the same native-value adapter for verbose, runtime and static trees.

    :param frame: Already-selected owner providing native and mask classifications.
    :param name: Selected semantic name, without another lookup.
    :param value: Already-resolved binding result.
    :returns: Protected bounded payload, or empty text when no consumer is enabled.
    """
    masked = is_name_masked(frame, name) or ACTIVE_MASKED_VALUE.get()
    if (
        frame.native_values
        and not masked
        and (internal_verbose_enabled() or ACTIVE_DISPLAY_CAPTURE.get() is not None)
    ):
        from lclang.lang.runtime.frame.inspection_rendering import native_value_payload

        return safe_repr(value, renderer=lambda item: native_value_payload(name, item))
    return render_display_value(value, masked=masked)


@guard_verbose_operation
def trace_binding_failure(
    error: BaseException,
    name: str,
    *,
    frame: Frame,
    cached: bool = False,
    phase: str = "resolving a binding",
) -> None:
    """Trace a selected binding failure without expanding its snapshots.

    :param error: Failure produced or returned by the existing lookup.
    :param name: Actual requested binding name.
    :param frame: Selected owner providing masking metadata.
    :param cached: Whether an existing failure cache supplied this observation.
    :param phase: Actual input or evaluation boundary where lookup failed.
    """
    if internal_verbose_enabled():
        trace_verbose_failure(
            error,
            name,
            phase=phase,
            stage="lookup",
            cached=cached,
            masked=is_name_masked(frame, name),
        )


@guard_verbose_operation
def trace_cached_failure_publication(
    name: str, error: Exception, *, owner: str = "unknown"
) -> None:
    """Describe publication only after the existing cache commit succeeds.

    :param name: Actual definition name committed to the failure cache.
    :param error: Committed failure whose identifier was established at detection.
    :param owner: Actual committing Frame identifier, or unknown without owner evidence.
    """
    from lclang.error.exception_base import LclError

    if internal_verbose_enabled() and isinstance(error, LclError):
        identity = error.verbose_failure_id
        if identity is not None:
            if collect_verbose_failure_event(identity, "Cached failures", name):
                collect_verbose_failure_event(identity, "Cache owners", f'{name}: "{owner}"')
                return
            emit_verbose_record(
                "evaluate",
                f"Stored the failed evaluation of {name} in cache (failure {identity})",
                failure_id=identity,
            )


@guard_verbose_operation
def trace_missing_binding(frame: Frame, name: str) -> None:
    """Describe an actual missing selection without rendering an exception.

    :param frame: Requesting Frame.
    :param name: Missing binding name.
    """
    emit_verbose_record("lookup", f'No binding for {name} was found from Frame "{frame.frame_id}"')

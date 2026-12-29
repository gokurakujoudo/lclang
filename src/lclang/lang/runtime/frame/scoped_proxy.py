"""Lazy attribute proxy for flat qualified Frame bindings.

Defines ``ProxyFrame``, ``FrameProxy``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from typing import TYPE_CHECKING, Any, Protocol, cast

from lclang.error import LclEvaluationError, RuntimeErrorCode
from lclang.error.exception_base import LclAttributeError, LclValidationError
from lclang.error.operation_guard import guard_async_failure, guard_constructor, guard_failure

if TYPE_CHECKING:
    from lclang.lang.runtime.frame.frame import Frame

from lclang.error import LclNameError
from lclang.lang.common.source_location import SourceSpan
from lclang.utils.scoped_proxy import ScopedProxyValue


class ProxyFrame(Protocol):
    """Describe the Frame lookup used by a proxy."""

    async def get_resolved(self, name: str, span: SourceSpan | None) -> object:
        """Resolve one complete qualified name.

        :param name: Complete flat binding key.
        :param span: Optional source span for structured diagnostics.
        :returns: Fully auto-awaited terminal value.
        """
        ...


@guard_constructor(LclValidationError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True)
class FrameProxy(ScopedProxyValue):
    """Expose qualified children through one requesting Frame.

    :param frame: Frame where every terminal lookup begins.
    :param path: Non-empty complete prefix segments.
    :param trace: Optional qualified terminal dependency recorder.
    """

    frame: ProxyFrame
    path: tuple[str, ...]
    trace: Callable[[str, SourceSpan], None] | None = None

    def __repr__(self) -> str:
        """Return a stable prefix-oriented representation.

        :returns: Qualified proxy label.
        """
        return f"FrameProxy({'.'.join(self.path)})"

    @guard_failure(LclAttributeError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
    def __getattr__(self, name: str) -> Any:
        """Return a nested proxy or terminal lookup awaitable.

        :param name: Python attribute segment.
        :returns: Nested proxy or coroutine resolving a real leaf.
        :raises LclAttributeError: If the qualified child is absent.
        """
        from lclang.lang.runtime.frame.binding_lookup import find_scoped_binding

        if name.startswith("_"):
            raise LclAttributeError(name, code=RuntimeErrorCode.E61_PROXY_ATTRIBUTE_NOT_FOUND)
        full = ".".join((*self.path, name))
        owner, kind = find_scoped_binding(self.frame, full)
        if owner is None:
            raise LclAttributeError(full, code=RuntimeErrorCode.E61_FULL)
        if kind == "proxy":
            return FrameProxy(self.frame, (*self.path, name), self.trace)
        return self.frame.get_resolved(full, None)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
    def __getitem__(self, name: str) -> Any:
        """Select a configured child even when its name matches a proxy attribute.

        :param name: Direct child identifier.
        :returns: Nested proxy or coroutine resolving a real leaf.
        :raises LclValidationError: If *name* is not text.
        :raises LclAttributeError: If the qualified child is absent.
        """
        if not isinstance(name, str):
            raise LclValidationError(
                "FrameProxy index must be text",
                code=RuntimeErrorCode.E61_FRAMEPROXY_INDEX_MUST_BE_TEXT,
            )
        # Bypass Python member lookup so names like "get" resolve as bindings.
        return self.__getattr__(name)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
    async def get(self, name: str, default: object = None) -> object:
        """Resolve one direct child or return a default when it is absent.

        :param name: Direct child name.
        :param default: Value returned unchanged when the child is absent.
        :returns: Nested proxy, resolved terminal value, or *default*.
        :raises LclValidationError: If *name* is not text.
        """
        from lclang.lang.runtime.frame.binding_evaluation import read_selected_binding
        from lclang.lang.runtime.frame.binding_lookup import select_binding

        if not isinstance(name, str):
            raise LclValidationError(
                "FrameProxy child name must be text",
                code=RuntimeErrorCode.E61_FRAMEPROXY_INDEX_MUST_BE_TEXT,
            )
        full = ".".join((*self.path, name))
        selected = select_binding(self.frame, full)
        owner, kind = selected.owner, selected.kind
        if owner is None:
            return default
        if kind == "proxy":
            return FrameProxy(self.frame, (*self.path, name), self.trace)
        return await read_selected_binding(cast("Frame", self.frame), full, None, selected)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
    async def field_names(self) -> list[str]:
        """Return alphabetically sorted identifiers for direct proxy children.

        :returns: Effective direct child names across the Frame hierarchy.
        """
        from lclang.lang.runtime.frame.binding_lookup import hierarchy_binding_names

        prefix = ".".join(self.path) + "."
        names = {
            name[len(prefix) :].split(".", 1)[0]
            for name in hierarchy_binding_names(self.frame)
            if name.startswith(prefix) and len(name) > len(prefix)
        }
        return sorted(names)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
    async def as_record[T](self, cls: type[T]) -> T:
        """Materialize direct children into one dataclass instance.

        :param cls: Dataclass type used as the record template.
        :returns: New dataclass instance containing present child values.
        :raises LclValidationError: If *cls* is not a dataclass type or required fields
           remain absent.
        :raises Exception: If resolving a present child fails.
        """
        if not isinstance(cls, type) or not is_dataclass(cls):
            raise LclValidationError(
                "FrameProxy record type must be a dataclass",
                code=RuntimeErrorCode.E61_FRAMEPROXY_RECORD_TYPE_MUST_BE_A_DATACLASS,
            )
        available = set(await self.field_names())
        values: dict[str, object] = {}
        for item in fields(cls):
            if item.init and item.name in available:
                values[item.name] = await self.get(item.name)
        return cls(**values)

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
    async def resolve_attribute(
        self,
        name: str,
        *,
        safe: bool,
        span: SourceSpan,
    ) -> object:
        """Resolve one LCL attribute with proxy-aware safe semantics.

        :param name: Attribute segment.
        :param safe: Whether missing descendants become ``None``.
        :param span: Complete attribute source span.
        :returns: Nested proxy, terminal value, or ``None``.
        :raises LclNameError: If an ordinary scoped child is absent.
        """
        from lclang.lang.runtime.frame.binding_evaluation import read_selected_binding
        from lclang.lang.runtime.frame.binding_lookup import select_binding

        full = ".".join((*self.path, name))
        selected = select_binding(self.frame, full)
        owner, kind = selected.owner, selected.kind
        if owner is None:
            if safe:
                return None
            raise LclNameError(
                f"unknown variable: {full}",
                span=span,
                code=RuntimeErrorCode.E61_UNKNOWN_VARIABLE,
            )
        if kind == "proxy":
            return FrameProxy(self.frame, (*self.path, name), self.trace)
        if self.trace is not None:
            self.trace(full, span)
        from lclang.lang.engine.evaluator.evaluation_journal import record_value_read
        from lclang.lang.runtime.frame.binding_lookup import is_name_masked

        result = await read_selected_binding(cast("Frame", self.frame), full, span, selected)
        record_value_read(full, result, span, masked=is_name_masked(self.frame, full))
        return result

    @guard_async_failure(LclEvaluationError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
    async def resolve_index(self, name: object, *, span: SourceSpan) -> object:
        """Resolve an LCL index while retaining qualified read evidence.

        :param name: Direct child identifier supplied by the index expression.
        :param span: Source range of the complete subscription.
        :returns: Nested proxy or resolved terminal value.
        :raises LclValidationError: If the index is not text.
        :raises LclAttributeError: If the child is absent or private.
        """
        from lclang.lang.runtime.frame.binding_lookup import select_binding

        if not isinstance(name, str):
            raise LclValidationError(
                "FrameProxy index must be text",
                code=RuntimeErrorCode.E61_FRAMEPROXY_INDEX_MUST_BE_TEXT,
            )
        full = ".".join((*self.path, name))
        if name.startswith("_"):
            raise LclAttributeError(name, code=RuntimeErrorCode.E61_PROXY_ATTRIBUTE_NOT_FOUND)
        if select_binding(self.frame, full).owner is None:
            raise LclAttributeError(full, code=RuntimeErrorCode.E61_FULL)
        return await self.resolve_attribute(name, safe=False, span=span)

    @guard_failure(LclEvaluationError, RuntimeErrorCode.E61_FRAME_PROXY_NATIVE_FAILURE)
    def with_trace(self, trace: Callable[[str, SourceSpan], None]) -> FrameProxy:
        """Return this proxy with one dynamic dependency recorder.

        :param trace: Callback receiving qualified terminal names and spans.
        :returns: Equivalent immutable traced proxy.
        """
        return FrameProxy(self.frame, self.path, trace)

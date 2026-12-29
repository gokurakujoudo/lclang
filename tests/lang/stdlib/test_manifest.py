"""Unit tests mirroring :mod:`lclang.lang.stdlib.builtin_manifest`."""

import asyncio
import inspect
import traceback
from collections.abc import Iterator
from dataclasses import FrozenInstanceError

import pytest

from lclang.error import GeneralErrorCode, LclValidationError, StandardLibraryErrorCode
from lclang.lang.stdlib import StdlibEntry, StdlibManifest


def test_entry_retains_opaque_value_and_immutable_metadata() -> None:
    """Manifest metadata never copies or invokes an exported value."""
    value = {"opaque": True}
    entry = StdlibEntry("constant", value, "One opaque constant.")
    assert entry.value is value
    with pytest.raises(FrozenInstanceError):
        entry.name = "other"  # type: ignore[misc]


@pytest.mark.parametrize("name", ["", "not-valid", "class", "_private", "items"])
def test_entry_rejects_invalid_or_reserved_export_names(name: str) -> None:
    """Exports must be reachable unambiguously through LCL attribute syntax."""
    with pytest.raises(LclValidationError):
        StdlibEntry(name, object(), "Valid summary.")


@pytest.mark.parametrize("summary", ["", "   ", "two\nlines"])
def test_entry_requires_a_non_blank_one_line_summary(summary: str) -> None:
    """Every reviewed export carries concise stable manifest documentation."""
    with pytest.raises(LclValidationError):
        StdlibEntry("value", object(), summary)


def test_manifest_detaches_ordered_entries_and_rejects_duplicates() -> None:
    """Declaration order is immutable and names are unique per namespace."""
    first = StdlibEntry("first", 1, "First value.")
    second = StdlibEntry("second", 2, "Second value.")
    entries = [first, second]
    manifest = StdlibManifest("tools", entries)
    entries.clear()
    assert manifest.entries == (first, second)
    with pytest.raises(LclValidationError, match="duplicate"):
        StdlibManifest("tools", (first, first))
    with pytest.raises(LclValidationError):
        StdlibManifest("tools", (object(),))  # type: ignore[arg-type]
    with pytest.raises(LclValidationError):
        StdlibManifest("not-valid", ())


def test_manifest_constructor_preserves_signature_and_callback_failures() -> None:
    """The constructor guard must keep native causes and pass through LCL errors."""
    assert tuple(inspect.signature(StdlibManifest).parameters) == ("namespace", "entries")
    with pytest.raises(LclValidationError) as missing:
        StdlibManifest("tools")  # type: ignore[call-arg]
    assert missing.value.code == GeneralErrorCode.E31_CALL_SIGNATURE
    assert isinstance(missing.value.__cause__, TypeError)

    class Entries:
        def __init__(self, error: BaseException) -> None:
            self.error = error

        def __iter__(self) -> Iterator[StdlibEntry]:
            raise self.error

    failure = ValueError("enumerating entries")
    with pytest.raises(LclValidationError) as native:
        StdlibManifest("tools", Entries(failure))
    assert native.value.code == StandardLibraryErrorCode.E11_BUILTIN_MANIFEST_NATIVE_FAILURE
    assert native.value.__cause__ is failure
    assert traceback.extract_tb(failure.__traceback__)[-1].name == "__iter__"
    original = LclValidationError("entries unavailable", code="app.entries")
    with pytest.raises(LclValidationError) as existing:
        StdlibManifest("tools", Entries(original))
    assert existing.value is original and existing.value.code == "app.entries"
    cancellation = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError) as cancelled:
        StdlibManifest("tools", Entries(cancellation))
    assert cancelled.value is cancellation

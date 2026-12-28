"""Public immutable diagnostics and propagation through strict exception trees."""

from copy import copy
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, cast

import pytest

from lclang.error import (
    AnalysisDiagnostic,
    ConfigLoadFrame,
    LanguageErrorCode,
    LclError,
    LclErrorGroup,
    LclFrozenAttributeError,
    LclSyntaxError,
    LclValidationError,
    RelatedLocation,
    TextEdit,
)
from lclang.error.exception_base import copy_diagnostic_context
from lclang.lang import SourceOrigin, SourceSnapshot
from lclang.lang.common.source_location import UNKNOWN_SPAN


def test_immutable_diagnostics_discard_snapshots_and_preserve_coordinates() -> None:
    """Neither the main range nor any child record exports the original source."""
    span = replace(UNKNOWN_SPAN, snapshot=SourceSnapshot("private", UNKNOWN_SPAN.start))
    opening = RelatedLocation(span, "Declared here", document_id=2)
    edit = TextEdit(span, "", document_id=3)
    diagnostic = AnalysisDiagnostic(
        "APP/TYPE",
        "warning",
        "Argument mismatch",
        span,
        document_id=3,
        related_locations=(opening,),
        expected_type="date",
        actual_type="int",
        suggestions=("Pass a date",),
        fixes=(edit,),
    )
    assert diagnostic.span is not None
    assert diagnostic.span == span and diagnostic.span.snapshot is None
    assert opening.span == edit.span == span
    assert opening.span.snapshot is edit.span.snapshot is None
    assert span.snapshot is not None and span.snapshot.text == "private"
    assert diagnostic.related_locations[0].document_id == 2
    assert diagnostic.fixes[0].document_id == diagnostic.document_id == 3
    assert diagnostic.fixes[0].replacement == ""
    assert diagnostic.expected_type == "date" and diagnostic.actual_type == "int"
    assert diagnostic.suggestions == ("Pass a date",)
    assert "private" not in repr(asdict(diagnostic))
    assert "private" not in repr(diagnostic)
    for record in (diagnostic, opening, edit):
        with pytest.raises(LclFrozenAttributeError):
            setattr(record, "document_id", 1)  # noqa: B010
    notice = AnalysisDiagnostic("APP", "information", "No changes", None)
    assert notice.span is None and notice.document_id is None
    assert notice.expected_type is None and notice.actual_type is None
    assert notice.fixes == () and notice.related_locations == () and notice.suggestions == ()


@pytest.mark.parametrize(
    ("record", "args", "fields", "code"),
    [
        (RelatedLocation, (None, "note"), {}, "LCL011181"),
        (RelatedLocation, (UNKNOWN_SPAN, ""), {}, "LCL011211"),
        (RelatedLocation, (UNKNOWN_SPAN, "note"), {"document_id": 1.0}, "LCL831142"),
        (TextEdit, (UNKNOWN_SPAN, object()), {}, "LCL011111"),
        (TextEdit, (UNKNOWN_SPAN, "]"), {"document_id": True}, "LCL831142"),
        (TextEdit, (UNKNOWN_SPAN, "]", 2), {}, "LCL031191"),
        (LclError, ("issue",), {"related_locations": (UNKNOWN_SPAN,)}, "LCL831131"),
    ],
)
def test_invalid_location_and_edit_arguments(
    record: type[object], args: tuple[object, ...], fields: dict[str, object], code: str
) -> None:
    """Reject invalid ranges, non-text payloads and positional document IDs."""
    with pytest.raises(LclValidationError) as caught:
        cast(Any, record)(*args, **fields)
    assert caught.value.code == code


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"severity": "info"}, "LCL831252"),
        ({"severity": []}, "LCL011111"),
        ({"code": ""}, "LCL011211"),
        ({"message": ""}, "LCL011211"),
        ({"document_id": "other"}, "LCL831142"),
        ({"span": "source"}, "LCL011181"),
        ({"expected_type": int}, "LCL011111"),
        ({"actual_type": object()}, "LCL011111"),
        ({"related_locations": [RelatedLocation(UNKNOWN_SPAN, "here")]}, "LCL831131"),
        ({"suggestions": (object(),)}, "LCL831131"),
        ({"fixes": ("replace",)}, "LCL831131"),
    ],
)
def test_invalid_diagnostic_fields(fields: dict[str, object], code: str) -> None:
    """A record cannot keep mutable sequences, type objects or arbitrary host values."""
    defaults = {"code": "APP", "severity": "error", "message": "failed", "span": None}
    with pytest.raises(LclValidationError) as caught:
        cast(Any, AnalysisDiagnostic)(**(defaults | fields))
    assert caught.value.code == code


def test_related_locations_survive_copy_loading_wrapping_and_groups() -> None:
    """Copy the declared tuple across loading, wrapping and splitting without double display."""
    locations = (RelatedLocation(UNKNOWN_SPAN, "Earlier binding", document_id=0),)
    original = LclSyntaxError("bad source", code="APP", related_locations=locations)
    original.__cause__ = ValueError("bad input")
    original.add_note("unchanged")
    derived = original.derive_config_context(ConfigLoadFrame(UNKNOWN_SPAN.origin))
    assert copy(original).related_locations == derived.related_locations == locations
    assert derived.__cause__ is original.__cause__
    derived.add_note("local")
    assert original.__notes__ == ["unchanged"]
    wrapped = LclError("loading")
    copy_diagnostic_context(derived, wrapped)
    wrapped.__cause__ = derived
    assert wrapped.related_locations == locations
    assert str(wrapped).count("Earlier binding") == 1
    assert "(document 0)" in str(wrapped)
    group = LclErrorGroup("errors", [original, LclError("other")])
    group.related_locations = locations
    selected, rest = group.split(LclSyntaxError)
    assert isinstance(selected, LclErrorGroup) and isinstance(rest, LclErrorGroup)
    assert selected.related_locations == rest.related_locations == locations
    assert selected.exceptions == (original,)
    group.masked = True
    assert "Earlier binding" not in str(group)
    assert "*masked*" in str(group)


@pytest.mark.parametrize("field", ["origin", "name", "path", "start", "end"])
def test_malformed_diagnostic_location_cannot_carry_a_snapshot(field: str) -> None:
    """Validate every nested source field before exposing the range to the renderer."""
    private = SourceSnapshot("PRIVATE", UNKNOWN_SPAN.start)
    span = replace(UNKNOWN_SPAN, origin=SourceOrigin(UNKNOWN_SPAN.origin.name, Path("app.lclcfg")))
    assert RelatedLocation(span, "valid").span.origin.path == Path("app.lclcfg")
    if field in ("name", "path"):
        bad_origin = replace(span.origin, **cast(Any, {field: private}))
        span = replace(span, origin=bad_origin)
    elif field == "origin":
        span = replace(span, origin=cast(Any, None))
    else:

        class UntrustedPosition:
            offset = 0
            payload = private

        span = replace(span, **cast(Any, {field: UntrustedPosition()}))
    with pytest.raises(LclValidationError) as caught:
        RelatedLocation(span, "unsafe")
    assert caught.value.code == "LCL011181"
    assert "PRIVATE" not in str(caught.value)


def test_diagnostics_accept_enum_codes_as_plain_text() -> None:
    """A registered enumeration can serve as a stable, detached code string."""
    diagnostic = AnalysisDiagnostic(
        LanguageErrorCode.E21_EXPECTED_CLOSER, "error", "Expected a closer", None
    )
    assert type(diagnostic.code) is str and diagnostic.code == "LCL121414"


def test_diagnostic_records_reject_values_with_hidden_payloads() -> None:
    """Subclasses of plain strings, tuples and frozen records can retain host state."""

    class PrivateText(str):
        payload = SourceSnapshot("PRIVATE", UNKNOWN_SPAN.start)

    class PrivateTuple(tuple[str, ...]):
        payload = SourceSnapshot("PRIVATE", UNKNOWN_SPAN.start)

    class PrivateEdit(TextEdit):
        payload = SourceSnapshot("PRIVATE", UNKNOWN_SPAN.start)

    with pytest.raises(LclValidationError):
        RelatedLocation(UNKNOWN_SPAN, PrivateText("note"))
    with pytest.raises(LclValidationError):
        TextEdit(UNKNOWN_SPAN, PrivateText("value"))
    for fields in (
        {"message": PrivateText("message")},
        {"actual_type": PrivateText("int")},
        {"suggestions": (PrivateText("value"),)},
        {"suggestions": PrivateTuple(("value",))},
        {"fixes": (PrivateEdit(UNKNOWN_SPAN, ""),)},
    ):
        defaults = {"code": "APP", "severity": "error", "message": "failed", "span": None}
        with pytest.raises(LclValidationError):
            cast(Any, AnalysisDiagnostic)(**(defaults | fields))

"""Precise related locations without changing primary expression diagnostics."""

from copy import copy
from enum import StrEnum
from pathlib import Path

import pytest

from lclang.error import (
    FStringScanError,
    InternalLiteralScanError,
    LclSyntaxError,
    LclValidationError,
    RelatedLocation,
)
from lclang.lang import SourceIndex, SourceName, SourceOrigin, parse_expression


@pytest.mark.parametrize(
    ("text", "opening", "closer", "code"),
    [
        ('([1, "])", # [\r\n2)', "[", "]", "LCL121414"),
        ("f([1], {'x': [1, 2]}]", "(", ")", "LCL121414"),
        ("[{'k': (1, 2)]", "{", "}", "LCL121414"),
        ("f([1,", "[", "]", "LCL121491"),
        ("[1, 2", "[", "]", "LCL121414"),
        ("obj[1:2", "[", "]", "LCL121414"),
        ("f(", "(", ")", "LCL121491"),
        ("[1,}", "[", "]", "LCL121491"),
    ],
)
def test_nearest_opening(text: str, opening: str, closer: str, code: str) -> None:
    """Only consumed, unpaired delimiters count, regardless of text and comments."""
    with pytest.raises(LclSyntaxError) as caught:
        parse_expression(text)
    error = caught.value
    assert error.code == code
    assert error.span is not None and error.span.end.offset == len(text)
    (location,) = error.related_locations
    index = SourceIndex(text)
    offset = text.index(opening)
    assert location.span.start == index.get_position_at(offset)
    assert location.span.end == index.get_position_at(offset + 1)
    assert location.span.snapshot is None
    assert opening in location.message and closer in location.message


@pytest.mark.parametrize("text", [")", "x +", "f(a=)", "[x + ]", "f(+*)", 'f"{a!b}"', 'f"}"'])
def test_unrelated_failures_have_no_opening(text: str) -> None:
    """Do not suggest that a balanced call needs another closing parenthesis."""
    with pytest.raises(LclSyntaxError) as caught:
        parse_expression(text)
    assert caught.value.related_locations == ()


@pytest.mark.parametrize(
    ("text", "opening", "code"),
    [
        ('f"{[1)}"', "[", "LCL114496"),
        ('f"{[1}"', "[", "LCL114492"),
        ('f"{[1', "[", "LCL114499"),
        ('f"{[', "[", "LCL114499"),
        ('f"{day"', "{", "LCL114492"),
        ('f"{day:', "{", "LCL114491"),
        ('f"{day:{[width)}}"', "[", "LCL114496"),
        ('f"""😀\r\n{obj(1]}"""', "(", "LCL114496"),
        ("f\"{f'{[1)}'}\"", "[", "LCL126491"),
        ('f"{[1 2]}"', "[", "LCL126491"),
    ],
)
def test_fstring_field_locations(text: str, opening: str, code: str) -> None:
    """The enclosing string still owns the error while a field names its own opener."""
    with pytest.raises(LclSyntaxError) as caught:
        parse_expression(text)
    error = caught.value
    assert error.code == code and error.span is not None
    assert error.span.start.offset == 0
    (location,) = error.related_locations
    start = text.index(opening)
    assert location.span.start == SourceIndex(text).get_position_at(start)
    assert location.span.end.offset == start + 1
    assert str(error).count("Related:") == 1
    if isinstance(error.__cause__, InternalLiteralScanError):
        assert copy(error.__cause__).opening_offset == start
        original = error.__cause__.__cause__
        assert isinstance(original, FStringScanError)
        assert copy(original).opening_offset == start


@pytest.mark.parametrize(
    ("text", "offset", "code"),
    [
        ('f"{', 2, "LCL114493"),
        ('f"{  ', 2, "LCL114493"),
        ('f"{\r\n', 2, "LCL114493"),
        ('f"{x:{', 5, "LCL114493"),
        ('f"{x!', 2, "LCL114471"),
        ('f"{x:{y!', 5, "LCL114471"),
    ],
)
def test_empty_fstring_and_conversion_at_eof(text: str, offset: int, code: str) -> None:
    """An incomplete field ends at EOF without losing the innermost opening brace."""
    with pytest.raises(LclSyntaxError) as caught:
        parse_expression(text)
    error = caught.value
    assert error.code == code
    assert error.span is not None
    assert error.span.end == SourceIndex(text).get_position_at(len(text))
    (location,) = error.related_locations
    assert location.span.start.offset == offset and location.span.end.offset == offset + 1
    assert isinstance(error.__cause__, InternalLiteralScanError)
    assert error.__cause__.end == len(text)
    assert "IndexError" not in str(error)


@pytest.mark.parametrize("text", ['f"{}"', 'f"{  }"', 'f"{x!}"', 'f"{x!z}"'])
def test_closed_field_at_invalid_marker_does_not_suggest_a_closer(text: str) -> None:
    """A present terminator cannot be missing even in an invalid field."""
    with pytest.raises(LclSyntaxError) as caught:
        parse_expression(text)
    assert caught.value.code in ("LCL114493", "LCL114471")
    assert not caught.value.related_locations


@pytest.mark.parametrize(("text", "code"), [("[1)", "LCL121414"), ('f"{', "LCL114493")])
def test_origin_subclasses_never_replace_a_strict_error(text: str, code: str) -> None:
    """Only the parser can adapt the origin when proposing a secondary range."""

    class FileName(StrEnum):
        TASKS = "tasks"

    class HostName(str):
        def __str__(self) -> str:
            raise AssertionError("do not invoke host display hooks")

    class HostOrigin(SourceOrigin):
        pass

    class HostPath(Path):
        pass

    name = SourceName("tasks")
    for origin in (
        SourceOrigin(SourceName(FileName.TASKS)),
        SourceOrigin(SourceName(HostName("tasks"))),
        HostOrigin(name),
        SourceOrigin(name, HostPath("tasks.lclcfg")),
    ):
        with pytest.raises(LclSyntaxError) as caught:
            parse_expression(text, origin=origin)
        error = caught.value
        assert error.code == code and error.span is not None
        assert error.span.origin is origin
        if type(origin.name) is not str:
            (related,) = error.related_locations
            assert related.span.origin.name == "tasks"
            assert type(related.span.origin.name) is str
        else:
            assert error.related_locations == ()
        with pytest.raises(LclValidationError):
            RelatedLocation(error.span, "unsafe")

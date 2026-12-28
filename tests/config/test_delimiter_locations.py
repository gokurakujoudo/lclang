"""Configuration syntax preserves original primary spans and detached opening locations."""

from enum import StrEnum

import pytest

from lclang.config import parse_config
from lclang.error import LclConfigSyntaxError, LclConfigVersionError, LclSyntaxError
from lclang.lang import SourceIndex, SourceName, SourcePosition


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_config_delimiter_locations(newline: str) -> None:
    """Ignore brackets in literals and comments across physical lines."""
    text = newline.join(["values: [", '    "😀[",', "    2, # ]", "    3", ")"])
    with pytest.raises(LclConfigSyntaxError) as caught:
        parse_config(text, source_name="tasks")
    error = caught.value
    assert error.code == "LCL121414"
    assert error.span is not None
    assert error.span.start == SourcePosition(5, 1, len(text) - 1)
    assert error.span.snapshot is not None and error.span.snapshot.text == text
    (opening,) = error.related_locations
    assert opening.span.start == SourcePosition(1, 9, 8)
    assert opening.span.end == SourcePosition(1, 10, 9)
    assert opening.span.origin == error.span.origin
    assert opening.span.snapshot is None
    assert isinstance(error.__cause__, LclSyntaxError)
    assert error.related_locations == error.__cause__.related_locations
    assert str(error).count('Related: "tasks":1:9') == 1


@pytest.mark.parametrize(
    "text",
    [
        'value: f"{[1)}"',
        "value: f\"{f'{[1)}'}\"",
        'import f"{__dir__}/{[1)}.lclcfg" as child',
        'using f"{__dir__}/{[1)}.lclcfg"',
        '__LCL_VERSION__: f"{[1)}"',
        'x: f"""foo\\\r\nbar\\ # {tag}\r\n{[1)}"""',
    ],
)
def test_config_fstring_lexical_boundaries(text: str) -> None:
    """Each adapter retains the opening position in the complete source."""
    with pytest.raises((LclConfigSyntaxError, LclConfigVersionError)) as caught:
        parse_config(text)
    (opening,) = caught.value.related_locations
    assert opening.span.start == SourceIndex(text).get_position_at(text.index("["))
    assert opening.span.snapshot is None


def test_masked_opening_is_detached_across_declaration_boundaries() -> None:
    """Keep the opening position without exposing this value or the following binding."""
    text = 'token!: ["secret",\nother!: "another"'
    with pytest.raises(LclConfigSyntaxError) as caught:
        parse_config(text)
    error = caught.value
    assert error.masked and error.code == "LCL121491"
    assert error.span is not None and error.span.start.offset == text.index("\n")
    (opening,) = error.related_locations
    assert opening.span.start == SourcePosition(1, 9, 8)
    assert opening.span.snapshot is None
    display = str(error)
    assert 'Related: "<memory>":1:9' in display and "*masked*" in display
    for secret in ("secret", "another"):
        assert secret not in display and secret not in repr(error.related_locations)


def test_empty_fstring_at_config_eof() -> None:
    """The configuration adapter translates the empty field to the document offset."""
    with pytest.raises(LclConfigSyntaxError) as caught:
        parse_config('x: f"{')
    error = caught.value
    assert error.code == "LCL114493"
    assert error.span is not None and error.span.end.offset == 6
    (opening,) = error.related_locations
    assert opening.span.start == SourcePosition(1, 6, 5)
    assert str(error).count('Related: "<memory>":1:6') == 1


def test_enum_source_name_preserves_strict_config_syntax_error() -> None:
    """A compatible name subclass cannot turn a parse error into a validation failure."""

    class FileName(StrEnum):
        TASKS = "tasks"

    with pytest.raises(LclConfigSyntaxError) as caught:
        parse_config("bad: [1)", source_name=FileName.TASKS)
    error = caught.value
    assert error.code == "LCL121414" and error.span is not None
    assert error.span.origin.name is SourceName(FileName.TASKS)
    (opening,) = error.related_locations
    assert type(opening.span.origin.name) is str and opening.span.origin.name == "tasks"
    assert opening.span.start.offset == 5
    assert str(error).count('Related: "tasks":1:6') == 1

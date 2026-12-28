"""Source coordinate round trips at Unicode and physical line boundaries."""

from dataclasses import FrozenInstanceError
from typing import cast

import pytest

from lclang.error import LclValidationError, get_error_code_path
from lclang.lang import SourceIndex, SourcePosition, Utf16Position


def test_every_boundary_in_mixed_source() -> None:
    """Treat each astral character as two UTF-16 units and CRLF as one line."""
    text = "A😀\r\n中𐀀😀\r\n\n\t🇬🇧\r"
    index = SourceIndex(text)
    assert index.text == text
    expected = [
        (0, 1, 1, 0),
        (1, 1, 2, 1),
        (2, 1, 3, 3),
        (4, 2, 1, 0),
        (5, 2, 2, 1),
        (6, 2, 3, 3),
        (7, 2, 4, 5),
        (9, 3, 1, 0),
        (10, 4, 1, 0),
        (11, 4, 2, 1),
        (12, 4, 3, 3),
        (13, 4, 4, 5),
        (14, 5, 1, 0),
    ]
    for offset, line, column, units in expected:
        position = SourcePosition(line, column, offset)
        editor = Utf16Position(line - 1, units)
        assert index.get_position_at(offset) == position
        assert index.get_offset_at(position) == offset
        assert index.convert_to_utf16(position) == editor
        assert index.convert_from_utf16(editor) == position


@pytest.mark.parametrize("text", ["", "abc\n", "a\u0301", "中\t😀a𠀀", "\n\r", "a\u2028b"])
def test_positions_match_original_prefixes(text: str) -> None:
    """Code units count original characters without normalization or tab expansion."""
    index = SourceIndex(text)
    for offset in range(len(text) + 1):
        prefix = text[:offset].replace("\r", "\n")
        line = prefix.count("\n")
        row = prefix.rpartition("\n")[2]
        editor = Utf16Position(line, len(row.encode("utf-16-le")) // 2)
        position = SourcePosition(line + 1, len(row) + 1, offset)
        assert index.get_position_at(offset) == index.convert_from_utf16(editor) == position
        assert index.convert_to_utf16(position) == editor
        assert index.get_offset_at(position) == offset


@pytest.mark.parametrize(
    ("offset", "code"),
    [(-1, "LCL812221"), (5, "LCL812221"), (2, "LCL812223"), (True, "LCL811141")],
)
def test_reject_invalid_offsets(offset: int, code: str) -> None:
    """Do not clamp an invalid offset to a neighboring boundary."""
    with pytest.raises(LclValidationError) as failure:
        SourceIndex("A\r\n😀").get_position_at(offset)
    assert failure.value.code == code


@pytest.mark.parametrize(
    ("position", "code"),
    [
        (SourcePosition(2, 1, 0), "LCL812241"),
        (SourcePosition(1, 2, 0), "LCL812241"),
        (SourcePosition(1, 2, 2), "LCL812223"),
        (SourcePosition(1, 3, 0), "LCL812221"),
        (SourcePosition(3, 1, 0), "LCL812221"),
        (SourcePosition(2, 1, 5), "LCL812221"),
    ],
)
def test_reject_invalid_source_positions(position: SourcePosition, code: str) -> None:
    """Check all three fields against the active text for either conversion."""
    source = SourceIndex("A\r\n😀")
    for convert in (source.get_offset_at, source.convert_to_utf16):
        with pytest.raises(LclValidationError) as failure:
            convert(position)
        assert failure.value.code == code
        assert get_error_code_path(code)[2] == "Coordinate conversion"


@pytest.mark.parametrize(
    ("line", "character", "code"),
    [
        (0, 1, "LCL812222"),
        (0, 3, "LCL812223"),
        (1, 1, "LCL812222"),
        (1, 3, "LCL812222"),
        (0, 4, "LCL812221"),
        (0, 5, "LCL812221"),
        (1, 5, "LCL812221"),
        (2, 0, "LCL812221"),
    ],
)
def test_reject_invalid_editor_positions(line: int, character: int, code: str) -> None:
    """Invalid editor positions must not wrap into later lines."""
    source = SourceIndex("😀\r\n😀😀")
    with pytest.raises(LclValidationError) as failure:
        source.convert_from_utf16(Utf16Position(line, character))
    assert failure.value.code == code


@pytest.mark.parametrize(
    ("line", "character", "code"),
    [(-1, 0, "LCL812221"), (0, -1, "LCL812221"), (False, 0, "LCL811141"), (0, True, "LCL811141")],
)
def test_editor_positions_require_unsigned_integers(line: int, character: int, code: str) -> None:
    """Boolean coordinates never stand in for integers."""
    with pytest.raises(LclValidationError) as failure:
        Utf16Position(line, character)
    assert failure.value.code == code


def test_public_inputs_and_snapshot_ownership() -> None:
    """Wrong input kinds fail before lookup and edits cannot mutate a previous view."""
    invalid: object = None
    with pytest.raises(LclValidationError, match="text"):
        SourceIndex(cast(str, invalid))
    before = SourceIndex("A😀")
    after = SourceIndex("AB")
    assert before.convert_to_utf16(SourcePosition(1, 3, 2)) == Utf16Position(0, 3)
    assert after.convert_to_utf16(SourcePosition(1, 3, 2)) == Utf16Position(0, 2)
    with pytest.raises(FrozenInstanceError):
        before.text = "AB"  # type: ignore[misc]
    with pytest.raises(LclValidationError, match="SourcePosition"):
        before.get_offset_at(cast(SourcePosition, invalid))
    with pytest.raises(LclValidationError, match="Utf16Position"):
        before.convert_from_utf16(cast(Utf16Position, invalid))
    assert "A😀" not in repr(before)

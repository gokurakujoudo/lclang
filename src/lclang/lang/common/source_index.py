"""Coordinate conversion between LCL source text and UTF-16 editors.

Defines ``SourceIndex`` and ``Utf16Position``.
"""

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import ClassVar

from lclang.error import DataModelErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure
from lclang.lang.common.source_location import SourcePosition


@guard_constructor(
    LclValidationError, DataModelErrorCode.E11_SOURCE_LOCATION_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class Utf16Position:
    """Represent a zero-based cursor location in a UTF-16 editor.

    :param line: Number of physical line breaks before the cursor.
    :param character: Number of UTF-16 code units from the start of the line.
    :raises LclValidationError: If either coordinate is negative or is not an integer.
    """

    line: int
    character: int

    def __post_init__(self) -> None:
        """Validate the coordinates that are independent of the source text.

        :raises LclValidationError: If either coordinate is negative or is not an integer.
        """
        if type(self.line) is not int or type(self.character) is not int:
            raise LclValidationError(
                "UTF-16 coordinates must be integers excluding bool",
                code=DataModelErrorCode.E11_COORDINATE_TYPE,
            )
        if self.line < 0 or self.character < 0:
            raise LclValidationError(
                "UTF-16 coordinates cannot be negative",
                code=DataModelErrorCode.E12_POSITION_OUT_OF_RANGE,
            )


@guard_constructor(
    LclValidationError, DataModelErrorCode.E11_SOURCE_LOCATION_CONSTRUCTION_NATIVE_FAILURE
)
@dataclass(frozen=True, slots=True)
class SourceIndex:
    """Map Unicode and UTF-16 positions in one immutable document.

    :param text: Original Unicode document, including its exact line endings.
    :raises LclValidationError: If the document is not a string.

    Construction scans the text once. The index stores line boundaries and
    one pair of offsets per non-BMP character. Lookups use binary search.
    """

    text: str = field(repr=False)
    _starts: tuple[int, ...] = field(init=False, repr=False, compare=False)
    _ends: tuple[int, ...] = field(init=False, repr=False, compare=False)
    _astral: tuple[int, ...] = field(init=False, repr=False, compare=False)
    _midpoints: tuple[int, ...] = field(init=False, repr=False, compare=False)

    # Unitless characters that end physical lines in the standalone expression lexer.
    # Document adapters can extend this set without changing the public constructor.
    _line_breaks: ClassVar[str] = "\r\n"

    def __post_init__(self) -> None:
        """Index line endings and the extra UTF-16 unit of each surrogate pair.

        :raises LclValidationError: If the document is not a string.
        """
        if not isinstance(self.text, str):
            raise LclValidationError(
                "source text must be a string",
                code=DataModelErrorCode.E11_SOURCE_SNAPSHOT_REQUIRES_TEXT_AND_A_SOURCEPOSITION,
            )
        starts = [0]
        ends: list[int] = []
        astral: list[int] = []
        midpoints: list[int] = []
        pattern = rf"\r\n|[{re.escape(self._line_breaks)}]|[\U00010000-\U0010ffff]"
        for match in re.finditer(pattern, self.text):
            if match[0][0] in self._line_breaks:
                ends.append(match.start())
                starts.append(match.end())
            else:
                astral.append(match.start())
                midpoints.append(match.start() + len(astral))
        ends.append(len(self.text))
        object.__setattr__(self, "_starts", tuple(starts))
        object.__setattr__(self, "_ends", tuple(ends))
        object.__setattr__(self, "_astral", tuple(astral))
        object.__setattr__(self, "_midpoints", tuple(midpoints))

    @guard_failure(
        LclValidationError, DataModelErrorCode.E11_SOURCE_LOCATION_CONSTRUCTION_NATIVE_FAILURE
    )
    def get_position_at(self, offset: int) -> SourcePosition:
        """Locate a code-point boundary, including the end of the document.

        :param offset: Zero-based Python string offset.
        :returns: One-based line and column with the supplied offset.
        :raises LclValidationError: If the offset is invalid or splits a CRLF pair.
        """
        if type(offset) is not int:
            raise LclValidationError(
                "offset must be an integer excluding bool",
                code=DataModelErrorCode.E11_COORDINATE_TYPE,
            )
        if not 0 <= offset <= len(self.text):
            raise LclValidationError(
                "offset outside the document", code=DataModelErrorCode.E12_POSITION_OUT_OF_RANGE
            )
        row = bisect_right(self._starts, offset) - 1
        if offset > self._ends[row]:
            raise LclValidationError(
                "position splits a CRLF newline", code=DataModelErrorCode.E12_SPLIT_CRLF
            )
        return SourcePosition(row + 1, offset - self._starts[row] + 1, offset)

    @guard_failure(
        LclValidationError, DataModelErrorCode.E11_SOURCE_LOCATION_CONSTRUCTION_NATIVE_FAILURE
    )
    def get_offset_at(self, position: SourcePosition) -> int:
        """Check the line, column and offset against this document.

        :param position: A complete LCL source position.
        :returns: The validated zero-based code-point offset.
        :raises LclValidationError: If any coordinate is invalid or the coordinates disagree.
        """
        if not isinstance(position, SourcePosition):
            raise LclValidationError(
                "expected a SourcePosition", code=DataModelErrorCode.E11_COORDINATE_TYPE
            )
        actual = self.get_position_at(position.offset)
        row = position.line - 1
        if row >= len(self._starts) or position.column > self._ends[row] - self._starts[row] + 1:
            raise LclValidationError(
                "line or column outside the document",
                code=DataModelErrorCode.E12_POSITION_OUT_OF_RANGE,
            )
        if actual != position:
            raise LclValidationError(
                "line and column disagree with the offset",
                code=DataModelErrorCode.E12_INCONSISTENT_POSITION,
            )
        return position.offset

    @guard_failure(
        LclValidationError, DataModelErrorCode.E11_SOURCE_LOCATION_CONSTRUCTION_NATIVE_FAILURE
    )
    def convert_to_utf16(self, position: SourcePosition) -> Utf16Position:
        """Count the extra UTF-16 units between the line start and the cursor.

        :param position: An LCL source position in this document.
        :returns: Zero-based editor line and UTF-16 character.
        :raises LclValidationError: If the position is invalid or inconsistent.
        """
        offset = self.get_offset_at(position)
        row = position.line - 1
        start = self._starts[row]
        extra = bisect_left(self._astral, offset) - bisect_left(self._astral, start)
        return Utf16Position(row, offset - start + extra)

    @guard_failure(
        LclValidationError, DataModelErrorCode.E11_SOURCE_LOCATION_CONSTRUCTION_NATIVE_FAILURE
    )
    def convert_from_utf16(self, position: Utf16Position) -> SourcePosition:
        """Remove the extra UTF-16 units before the requested position.

        :param position: Zero-based editor line and UTF-16 character.
        :returns: A one-based LCL position with a zero-based code-point offset.
        :raises LclValidationError: If the position is invalid or splits a pair.
        """
        if not isinstance(position, Utf16Position):
            raise LclValidationError(
                "expected a Utf16Position", code=DataModelErrorCode.E11_COORDINATE_TYPE
            )
        row = position.line
        if row >= len(self._starts):
            raise LclValidationError(
                "line outside the document", code=DataModelErrorCode.E12_POSITION_OUT_OF_RANGE
            )
        start = self._starts[row]
        units = start + bisect_left(self._astral, start) + position.character
        pairs = bisect_left(self._midpoints, units)
        offset = units - pairs
        if offset > self._ends[row]:
            if offset == self._ends[row] + 1 and self.text.startswith("\r\n", self._ends[row]):
                raise LclValidationError(
                    "position splits a CRLF newline", code=DataModelErrorCode.E12_SPLIT_CRLF
                )
            raise LclValidationError(
                "UTF-16 character outside the line",
                code=DataModelErrorCode.E12_POSITION_OUT_OF_RANGE,
            )
        if pairs < len(self._midpoints) and self._midpoints[pairs] == units:
            raise LclValidationError(
                "position splits a UTF-16 surrogate pair",
                code=DataModelErrorCode.E12_SPLIT_UTF16_PAIR,
            )
        return SourcePosition(row + 1, offset - start + 1, offset)

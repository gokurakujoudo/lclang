"""Check callback shape compatibility and overload-specific generic evidence."""

import pytest

from lclang.lang.analysis.overload_resolution import resolve_call
from lclang.lang.analysis.type_matching import accepts_callback
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor
from tests.lang.analysis.call_fixtures import (
    BOOLEAN,
    INTEGER,
    TEXT,
    VARIABLE,
    make_signature,
    parse_call,
)

DAY = ParameterSpec("day", INTEGER, kind="keyword_only")
VALUE = ParameterSpec("value", INTEGER, kind="positional_only")
OPTIONAL = ParameterSpec("value", INTEGER, kind="positional_only", required=False)
UNUSED = ParameterSpec("unused", INTEGER, required=False)
KEYWORDS = ParameterSpec("kwargs", INTEGER, kind="var_keyword")


@pytest.mark.parametrize(
    ("actual", "expected", "accepted"),
    [
        ((VALUE,), (DAY,), False),
        ((UNUSED, DAY), (DAY,), True),
        ((VALUE,), (OPTIONAL,), False),
        ((OPTIONAL,), (VALUE,), True),
        ((DAY,), (ParameterSpec("day", INTEGER, kind="keyword_only", required=False),), False),
        ((DAY,), (ParameterSpec("when", INTEGER, kind="keyword_only"),), False),
        ((ParameterSpec("day", INTEGER),), (DAY,), True),
        ((KEYWORDS,), (DAY,), True),
        ((KEYWORDS,), (DAY, ParameterSpec("other", INTEGER, kind="keyword_only")), True),
        ((ParameterSpec("day", INTEGER),), (VALUE, DAY), False),
        ((VALUE, DAY), (VALUE,), False),
        ((VALUE,), (ParameterSpec("label", TEXT, kind="positional_only"),), False),
    ],
)
def test_callback_shapes(
    actual: tuple[ParameterSpec, ...], expected: tuple[ParameterSpec, ...], accepted: bool
) -> None:
    """Match required positional and named slots without consuming unrelated defaults."""
    assert (
        accepts_callback(CallableSignature(actual, BOOLEAN), CallableSignature(expected, BOOLEAN))
        is accepted
    )


def test_infer_only_compatible_callback_overload() -> None:
    """An overload that cannot accept the planned integer call supplies no result type."""
    provided = TypeDescriptor(
        "callable",
        signatures=(
            make_signature(TEXT, TEXT),
            make_signature(INTEGER, INTEGER),
        ),
    )
    expected = TypeDescriptor("callable", signatures=(CallableSignature((VALUE,), VARIABLE),))
    result = resolve_call(
        parse_call("f(run)"), (make_signature(expected, VARIABLE),), lambda _: provided
    )
    assert result.return_type == INTEGER
    assert not result.issues


def test_generic_keyword_evidence_uses_its_name_instead_of_ordinal() -> None:
    """Skip an unrelated optional positional parameter when inferring a keyword type."""
    provided = TypeDescriptor(
        "callable",
        signatures=(
            CallableSignature(
                (
                    UNUSED,
                    ParameterSpec(
                        "day",
                        TEXT,
                        kind="keyword_only",
                    ),
                ),
                BOOLEAN,
            ),
        ),
    )
    expected = TypeDescriptor(
        "callable",
        signatures=(
            CallableSignature(
                (
                    ParameterSpec(
                        "day",
                        VARIABLE,
                        kind="keyword_only",
                    ),
                ),
                BOOLEAN,
            ),
        ),
    )
    result = resolve_call(
        parse_call("f(run)"), (make_signature(expected, VARIABLE),), lambda _: provided
    )
    assert result.return_type == TEXT
    assert not result.issues

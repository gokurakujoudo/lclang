"""Unit tests mirroring :mod:`lclang.lang.ast.call_argument_nodes`."""

import pytest

from lclang.error import LclValidationError
from lclang.lang.ast import LclConstant, LclName
from lclang.lang.ast.call_argument_nodes import (
    LclKeywordArgument,
    LclKeywordUnpackArgument,
    LclPositionalArgument,
    LclStarArgument,
)
from lclang.lang.ast.primary_nodes import LclCall
from lclang.lang.common.identifiers import VarName


def test_call_children_preserve_receiver_then_arguments() -> None:
    """Calls retain explicit argument wrappers and source ordering."""
    function = LclName(identifier=VarName("function"))
    first = LclConstant(value=1)
    second = LclConstant(value=2)
    arguments = (
        LclPositionalArgument(first),
        LclStarArgument(second),
        LclKeywordArgument(VarName("key"), first),
        LclKeywordUnpackArgument(second),
    )
    call = LclCall(function, arguments)
    assert call.children() == (function, *arguments)
    assert tuple(argument.children() for argument in arguments) == (
        (first,),
        (second,),
        (first,),
        (second,),
    )


def test_keyword_argument_rejects_empty_name() -> None:
    """Explicit keyword arguments always have a usable identifier."""
    with pytest.raises(LclValidationError):
        LclKeywordArgument(VarName(""), LclConstant(value=None))


def test_argument_wrappers_keep_positional_and_keyword_field_order() -> None:
    """Moving value into a common base can reverse the named form's arguments."""
    value = LclConstant(value=7)
    name = VarName("answer")
    pairs = (
        (LclPositionalArgument(value), LclPositionalArgument(value=value)),
        (LclStarArgument(value), LclStarArgument(value=value)),
        (LclKeywordArgument(name, value), LclKeywordArgument(value=value, name=name)),
        (LclKeywordUnpackArgument(value), LclKeywordUnpackArgument(value=value)),
    )
    for positional, keyword in pairs:
        fields = ("name", "value") if isinstance(positional, LclKeywordArgument) else ("value",)
        assert type(positional).__match_args__ == fields
        assert type(positional).__slots__ == fields
        assert repr(positional) == repr(keyword)
        assert positional == keyword and positional.children() == (value,)
        assert not hasattr(positional, "__dict__")
    assert len({argument for argument, _ in pairs}) == 4

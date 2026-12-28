"""Compare selected builtin signatures with actual LCL call results."""

from datetime import timedelta

import pytest

from lclang.error import LclEvaluationError
from lclang.lang import define_frame, define_module
from lclang.lang.stdlib import get_standard_types


@pytest.mark.asyncio
async def test_date_differences_and_numeric_division() -> None:
    """A duration remainder and a numeric remainder have different types."""
    module = define_module("dates", {"d": 'parse_ymd("20260101") - parse_ymd("20260102")'})
    async with define_frame(module) as frame:
        assert await frame.evaluate("abs(d)") == timedelta(days=1)
        assert await frame.evaluate("divmod(d, d)") == (1, timedelta(0))
        assert await frame.evaluate("divmod(5, 2)") == (2, 1)
        assert await frame.evaluate("divmod(5.0, 2)") == (2.0, 1.0)
        with pytest.raises(LclEvaluationError) as invalid:
            await frame.evaluate('divmod("1", "2")')
        assert isinstance(invalid.value.__cause__, TypeError)
    roots = get_standard_types().bindings
    results = {
        tuple(p.type.name for p in form.parameters): tuple(t.name for t in form.return_type.args)
        for form in roots["divmod"].type.signatures
    }
    assert results["timedelta", "timedelta"] == ("int", "timedelta")
    assert results["int", "int"] == ("int", "int")
    assert results["float", "int"] == results["int", "float"] == ("float", "float")
    assert results["float", "float"] == ("float", "float")
    assert all(None not in params and "str" not in params for params in results)
    assert ("timedelta", "int") not in results
    assert all(
        p.kind == "positional_only"
        for form in roots["divmod"].type.signatures
        for p in form.parameters
    )
    assert any(
        form.parameters[0].type.name == form.return_type.name == "timedelta"
        for form in roots["abs"].type.signatures
    )


@pytest.mark.asyncio
async def test_boolean_rounding_and_empty_or_nonempty_sum() -> None:
    """Arithmetic promotes booleans, while empty sum keeps the supplied start."""
    async with define_frame() as frame:
        rounded = await frame.evaluate("round(True, 0)")
        total = await frame.evaluate("sum([True], True)")
        assert type(rounded) is int and rounded == 1
        assert type(total) is int and total == 2
        assert await frame.evaluate("sum([], True)") is True
    roots = get_standard_types().bindings
    assert any(
        form.parameters[0].type.name == "bool"
        and len(form.parameters) == 2
        and form.return_type.name == "int"
        for form in roots["round"].type.signatures
    )
    assert any(
        form.parameters[0].type.args[0].name == "bool"
        and len(form.parameters) == 2
        and form.parameters[1].type.name == "bool"
        and {arg.name for arg in form.return_type.args} == {"bool", "int"}
        for form in roots["sum"].type.signatures
    )


@pytest.mark.asyncio
async def test_decoding_without_a_source_and_rejection_of_text() -> None:
    """Encoding and errors can be supplied independently of an input buffer."""
    async with define_frame() as frame:
        assert await frame.evaluate('str(encoding="UTF-8")') == ""
        assert await frame.evaluate('str(errors="ignore")') == ""
        assert await frame.evaluate('str(b"abc", encoding="UTF-8")') == "abc"
        with pytest.raises(LclEvaluationError) as invalid:
            await frame.evaluate('str("abc", encoding="UTF-8")')
        assert isinstance(invalid.value.__cause__, TypeError)
    ordinary, decoding = get_standard_types().bindings["str"].type.signatures
    assert [p.name for p in ordinary.parameters] == ["object"]
    assert [p.name for p in decoding.parameters] == ["object", "encoding", "errors"]
    assert all(not p.required and p.kind == "positional_or_keyword" for p in decoding.parameters)
    assert {t.name for t in decoding.parameters[0].type.args} == {"bytes", "bytearray"}


@pytest.mark.asyncio
async def test_dictionary_from_lists_of_pairs() -> None:
    """List elements do not encode a fixed key and value position."""
    async with define_frame() as frame:
        assert await frame.evaluate('dict([["a", 1], ["b", 2]])') == {"a": 1, "b": 2}
    assert any(
        form.parameters
        and form.parameters[0].type.name == "Iterable"
        and form.parameters[0].type.args[0].name == "list"
        and [arg.kind for arg in form.return_type.args] == ["unknown", "unknown"]
        for form in get_standard_types().bindings["dict"].type.signatures
    )


@pytest.mark.asyncio
async def test_scoped_environment_bindings_override_both_access_forms() -> None:
    """The standard snapshot describes the fallback independently of the current scope."""
    module = define_module("ports", {"env.PORT": "8000", "env.EMPTY": "None"})
    async with define_frame(module) as frame:
        assert await frame.evaluate("env.PORT") == 8000
        assert await frame.evaluate('env.get("PORT", "80")') == 8000
        assert await frame.evaluate('env.get("EMPTY", "80")') is None
    snapshot = get_standard_types()
    members = {m.name: m for m in snapshot.declarations["Environment"].members}
    assert "PORT" not in members and "env.PORT" not in snapshot.bindings
    (fallback,) = snapshot.bindings["env"].type.args
    assert fallback == members["get"].type.signatures[0].return_type
    assert [t.kind for t in fallback.args] == ["named", "none"]
    assert fallback.args[0].name == "str"

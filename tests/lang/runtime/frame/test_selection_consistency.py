"""All public Frame operations honor the same selection precedence."""

from unittest.mock import patch

import pytest

from lclang.error import LclEvaluationError, LclNameError
from lclang.lang import Frame, define_module
from lclang.lang.runtime.frame import binding_lookup
from lclang.lang.runtime.frame.variable_inspection import VariableInspectionStatus


@pytest.mark.asyncio
async def test_selection_is_shared_by_lookup_inspection_and_refresh() -> None:
    """A real definition, inherited value and runtime reservation have distinct owners."""
    parent_module = define_module("orders", {"count": "2", "fee": "3", "cost": "4"})
    child_module = define_module(
        "view",
        {"count": "7", "cost": "RUNTIME_OVERRIDE", "price": "RUNTIME_OVERRIDE", "tax.rate": "5"},
    )
    async with (
        Frame(parent_module) as parent,
        parent.derive(child_module, {"count": 9, "price": 11}) as child,
    ):
        for name, value, owner in (("count", 7, child), ("cost", 4, parent), ("fee", 3, parent)):
            with patch.object(
                binding_lookup, "select_binding", wraps=binding_lookup.select_binding
            ) as select:
                node = child.get_definition(name)
                select.assert_called_once_with(child, name)
            assert node is owner.module.definitions[name]
            assert child.inspect_variable(name).definition is node
            assert child.inspect_variable(name).defined_at is owner
            assert await child.get(name) == value
            assert await child.recalculate(name) == value

        assert child.get_definition("price") is None
        assert child.inspect_variable("price").current_value == 11
        assert await child.get("price") == 11
        assert child.get_definition("tax") is None
        assert child.inspect_variable("tax").status is VariableInspectionStatus.FRAME_PROXY
        assert await child.get("tax.rate") == 5
        for name in ("price", "tax"):
            with pytest.raises(LclEvaluationError):
                await child.recalculate(name)
            with pytest.raises(LclEvaluationError):
                child.dependency_snapshot(name)

        assert child.get_definition("absent") is None
        assert isinstance(child.inspect_variable("absent").current_exception, LclNameError)
        assert await child.get("absent", None) is None
        with pytest.raises(LclNameError):
            await child.recalculate("absent")

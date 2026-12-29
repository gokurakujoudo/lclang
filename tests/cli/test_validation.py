"""Behavioural tests for CLI validation helpers."""

import pytest

from lclang.cli.declaration_validation import (
    freeze_mapping,
    normalize_text,
    require_lcl_qualified_name,
)
from lclang.error import DataModelErrorCode, LclValidationError


@pytest.mark.parametrize("name", ["配置", "设备.reading_2"])
def test_cli_accepts_single_and_qualified_binding_names(name: str) -> None:
    """CLI declarations preserve all validated segments."""
    assert require_lcl_qualified_name(name, "override key") == name


@pytest.mark.parametrize(
    "value", ["bad-key", "value +", 1, "a..b", ".first", "last.", "if", "x.if"]
)
def test_cli_binding_failures_preserve_field_code_and_cause(value: object) -> None:
    """A CLI field adds context without losing the binding validator's diagnostic."""
    with pytest.raises(LclValidationError, match="override key") as caught:
        require_lcl_qualified_name(value, "override key")
    cause = caught.value.__cause__
    assert isinstance(cause, LclValidationError)
    expected = (
        DataModelErrorCode.E41_INVALID_QUALIFIED_BINDING_NAME
        if isinstance(value, str)
        else DataModelErrorCode.E41_BINDING_NAME_MUST_BE_A_STRING
    )
    assert caught.value.code == cause.code == expected
    assert (value if isinstance(value, str) else "string") in cause.message


def test_text_and_mapping_validation() -> None:
    """Helpers normalize valid input and detach caller mappings."""
    assert normalize_text("  hello\n world ", "summary") == "hello world"
    source = {"x": 1}
    frozen = freeze_mapping(source, "values")
    source["x"] = 2
    assert frozen == {"x": 1}
    with pytest.raises(LclValidationError, match="summary"):
        normalize_text(1, "summary")  # type: ignore[arg-type]
    with pytest.raises(LclValidationError, match="mapping"):
        freeze_mapping(1, "values")  # type: ignore[arg-type]
    with pytest.raises(LclValidationError, match="names"):
        freeze_mapping({1: "x"}, "values")  # type: ignore[dict-item]

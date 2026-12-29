"""Only a complete expression can supply a strict root to an editor query."""

import pickle
from dataclasses import replace

from lclang.config import parse_config_tolerant
from lclang.lang import parse_expression, parse_expression_tolerant
from lclang.lang.engine.parser.tolerant_parse_result import (
    get_expression_fragments,
    get_strict_expression,
)


def test_strict_root_and_fragment_share_identity_after_serialization() -> None:
    """A complete formatted string retains one root when its revision is copied."""
    source = 'f"{price + 1}"'
    parsed = parse_expression_tolerant(source, revision="7")
    for result in (parsed, pickle.loads(pickle.dumps(parsed))):
        root = get_strict_expression(result)
        assert root == parse_expression(source)
        assert root is get_expression_fragments(result)[0]
        assert result.revision == "7"
    assert get_strict_expression(replace(parsed, revision="8")) is None


def test_single_recovered_fragment_is_not_an_executable_expression() -> None:
    """A configuration, missing attribute or lexical failure lacks a strict root."""
    draft = parse_expression_tolerant("price.")
    assert len(get_expression_fragments(draft)) == 1
    assert get_strict_expression(draft) is None
    assert get_strict_expression(parse_expression_tolerant("price + $")) is None
    assert get_strict_expression(parse_config_tolerant("price: 42")) is None

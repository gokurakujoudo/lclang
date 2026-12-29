"""Help text published with inspected Python functions."""

import json
from typing import overload

from lclang.lang.types import TypeEnvironment, export_type_metadata


def test_inspected_help_survives_export() -> None:
    """The snapshot retains public descriptions after the function changes."""

    def adjust(value: int, *args: int, x: int, **kwargs: int) -> int:
        """Adjust a reading.

        Use :class:`int` values.

        :param int x: Offset in degrees:
            positive or negative.
        :param *args: More readings.
        :param **kwargs: Calibration values.
        :param missing: Ignore this.
        :param ***: Missing name.
        :param return: Invalid name.
        :type x: str
        :returns:
            Adjusted reading.
        :rtype: str
        """
        raise AssertionError

    env = TypeEnvironment()
    env.define_function("adjust", adjust, description="Calibration")
    adjust.__doc__ = None
    snapshot = env.freeze()
    binding = snapshot.bindings["adjust"]
    assert binding.description == "Calibration"
    (sig,) = binding.type.signatures
    assert sig.description == "Adjust a reading.\n\nUse :class:`int` values."
    assert sig.return_description == "Adjusted reading."
    assert sig.return_type.name == "int"
    assert [p.description for p in sig.parameters] == [
        "",
        "More readings.",
        "Offset in degrees:\npositive or negative.",
        "Calibration values.",
    ]
    assert sig.parameters[2].type.name == "int"
    data = json.loads(json.dumps(export_type_metadata(snapshot)))
    (info,) = data["bindings"]["adjust"]["type"]["signatures"]
    assert info["description"] == sig.description
    assert info["return_description"] == sig.return_description
    assert info["parameters"][2]["description"] == sig.parameters[2].description


def test_overload_help_falls_back_per_field() -> None:
    """Overloads can specialize individual fields in shared documentation."""

    @overload
    def read(x: int) -> int:  # noqa: D418 - exercise overload-specific help
        """Read a number.

        :param x: Numeric key.
        """
        ...

    @overload
    def read(x: str) -> str:  # noqa: D418 - exercise overload-specific help
        """:return: Text."""
        ...

    def read(x: int | str) -> int | str:
        """Read a value.

        :param x: Lookup key.
        :returns: Value.
        """
        return x

    env = TypeEnvironment()
    env.define_function("read", read)
    binding = env.freeze().bindings["read"]
    assert binding.description == "Read a value."
    first, second = binding.type.signatures
    assert first.description == "Read a number."
    assert first.parameters[0].description == "Numeric key."
    assert first.return_description == "Value."
    assert second.description == "Read a value."
    assert second.parameters[0].description == "Lookup key."
    assert second.return_description == "Text."


def test_explicit_signatures_replace_bound_method_help() -> None:
    """An explicit signature takes precedence over a bound method docstring."""

    class Reader:
        def read(self, value: int) -> int:
            """Read one value.

            :param self: Receiver.
            :param value: Input.
            """
            return value

    def identity(value: int) -> int:
        """Return the input."""
        return value

    env = TypeEnvironment()
    env.define_function("identity", identity)
    manual = env.freeze().bindings["identity"].type.signatures
    env.define_function("read", Reader().read)
    env.define_function("custom", Reader().read, signatures=manual)
    bindings = env.freeze().bindings
    assert bindings["read"].description == "Read one value."
    assert bindings["custom"].description == ""
    (bound,) = bindings["read"].type.signatures
    assert [p.description for p in bound.parameters] == ["Input."]
    assert bound.return_description == ""
    (custom,) = bindings["custom"].type.signatures
    assert custom.description == "Return the input."
    assert custom.parameters[0].description == ""

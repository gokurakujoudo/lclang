"""Extract signature help from Python docstrings.

Defines ``read_function_help``.
"""

import re
from inspect import cleandoc


def read_function_help(doc: object) -> dict[str, str]:
    """Collect leading prose and the supported top-level rST fields.

    :param doc: Raw Python docstring, which may be absent or replaced.
    :returns: Descriptions keyed by parameter name, the empty string for
        the function, and the reserved Python keyword ``return`` for the result.
    """
    if type(doc) is not str:
        return {}
    text = cleandoc(doc)
    pattern = r"^:([^:\n]+):(?=[ \t]|$)([^\n]*(?:\n(?:[ \t][^\n]*|$))*)"
    fields = list(re.finditer(pattern, text, re.MULTILINE))
    if not fields:
        return {"": text}
    summary = text[: fields[0].start()].rstrip()
    help_text = {"": summary} if summary else {}
    for field in fields:
        label = field[1].split()
        if label in (["return"], ["returns"]):
            key = "return"
        elif len(label) >= 2 and label[0] == "param":
            key = label[-1].lstrip("*")
            if not key.isidentifier() or key == "return":
                continue
        else:
            continue
        help_text[key] = cleandoc(field[2])
    return help_text

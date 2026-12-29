"""Run the built-in lclang CLI through ``python -m lclang.cli``.

Dispatches ``check_lcl`` before starting the runtime commands in ``LCLANG_CLI_ENTRANCE``.
"""

import asyncio
import sys

from lclang.cli.builtin_command import LCLANG_CLI_ENTRANCE

if __name__ == "__main__":
    if sys.argv[1:2] == ["check_lcl"]:
        from lclang.cli.static_check import run_check

        raise SystemExit(run_check(sys.argv[2:]))
    raise SystemExit(asyncio.run(LCLANG_CLI_ENTRANCE.run()))

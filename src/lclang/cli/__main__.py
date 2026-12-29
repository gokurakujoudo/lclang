"""Run the built-in lclang CLI through ``python -m lclang.cli``.

Dispatches ``check_lcl`` directly. Other commands use ``run_entrance`` with the
module invocation and a runnable example.
"""

import asyncio
import sys

from lclang.cli.builtin_command import LCLANG_CLI_ENTRANCE
from lclang.cli.command_runner import run_entrance

if __name__ == "__main__":
    if sys.argv[1:2] == ["check_lcl"]:
        from lclang.cli.static_check import run_check

        raise SystemExit(run_check(sys.argv[2:]))
    raise SystemExit(
        asyncio.run(
            run_entrance(
                LCLANG_CLI_ENTRANCE,
                usage_label="python -m lclang.cli",
                example='python -m lclang.cli eval_lcl -o RESULT "LCL[6 * 7]"',
            )
        )
    )

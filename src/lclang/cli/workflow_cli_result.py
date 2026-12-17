"""Retain a workflow's root outcome while the CLI closes command resources.

Defines ``WorkflowCliResult``.
"""

from dataclasses import dataclass, field

from lclang.cli.cli_models import CliResult
from lclang.error import CliErrorCode, LclValidationError
from lclang.error.native_wrap import is_ordinary_failure
from lclang.error.operation_guard import guard_constructor
from lclang.logger import Logger


@guard_constructor(LclValidationError, CliErrorCode.E14_CLI_MODEL_CONSTRUCTION_NATIVE_FAILURE)
@dataclass(frozen=True, slots=True, kw_only=True)
class WorkflowCliResult(CliResult):
    """Keep log metadata separate from the public command result value.

    :param result_status: CLI status before command cleanup.
    :param description: Command output, empty for a workflow.
    :param workflow_id: Dot-separated command path used in the status tree heading.
    :param root_status: Final workflow status label, independent of the CLI code.
    """

    workflow_id: str = field(compare=False)
    root_status: str = field(compare=False)

    def __eq__(self, other: object) -> bool:
        """Compare the same two fields as a plain handler result.

        :param other: Candidate CLI result.
        :returns: Whether both public fields match.
        """
        return (
            isinstance(other, CliResult)
            and self.result_status == other.result_status
            and self.description == other.description
        )

    def log_summary(self, logger: Logger, exit_code: int) -> None:
        """Submit one INFO record without changing the outcome if logging fails.

        :param logger: Active command logger before shutdown.
        :param exit_code: Code after command cleanup and output.
        :raises BaseException: If a control signal interrupts logging.
        """
        try:
            logger.info(
                "workflow=%s root_status=%s exit_code=%d",
                self.workflow_id,
                self.root_status,
                exit_code,
                compact=True,
            )
        except Exception as error:
            if not is_ordinary_failure(error):
                raise

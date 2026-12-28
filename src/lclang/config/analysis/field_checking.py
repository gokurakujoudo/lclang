"""Validate the effective type of a configuration field.

Defines ``check_field``.
"""

from lclang.config.analysis.config_schema import ConfigField
from lclang.config.analysis.declaration_index import DefinitionSite
from lclang.error import AnalysisDiagnostic, ConfigurationErrorCode
from lclang.lang.analysis.assignability import check_assignment
from lclang.lang.analysis.inference_state import InferenceState, describe_type


def check_field(state: InferenceState, site: DefinitionSite, field: ConfigField) -> None:
    """Locate incompatible expressions using the same rules as call arguments.

    :param state: Inference evidence for the document containing the definition.
    :param site: Effective configuration assignment.
    :param field: Rule selected for the complete path.
    """
    state.expected_types[id(site.expression)] = field.type
    actual = state.read(site.expression)
    issues = check_assignment(
        site.expression,
        actual,
        field.type,
        state.read,
        declarations=state.declarations,
        strict_enums=state.options.strict_enums,
    )
    name = site.symbol.qualified_name
    for issue in issues:
        expected_type = actual_type = None
        if name in state.scope.masked_names:
            message = "Type mismatch in a masked configuration field."
        else:
            expected_type = describe_type(issue.expected or field.type)
            actual_type = describe_type(issue.actual or actual)
            message = (
                f"Field '{name}' expects {describe_type(field.type)}, "
                f"received {describe_type(actual)}."
            )
            if issue.node is not site.expression:
                message += f" Expected {expected_type} here, received {actual_type}."
        state.diagnostics.append(
            AnalysisDiagnostic(
                ConfigurationErrorCode.E41_FIELD_TYPE_MISMATCH,
                "warning" if issue.warning else "error",
                message,
                issue.node.span,
                document_id=state.document_id,
                expected_type=expected_type,
                actual_type=actual_type,
            )
        )

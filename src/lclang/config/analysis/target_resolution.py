"""Resolve static and host-selected file targets without evaluating directives.

Defines ``read_static_target`` and ``resolve_target``.
"""

from dataclasses import replace
from pathlib import Path

from lclang.config.analysis.config_sources import normalize_path
from lclang.config.analysis.dynamic_targets import DynamicTargets
from lclang.config.analysis.import_resolution import ImportResolution
from lclang.config.config_document import ConfigImport, ConfigUsing
from lclang.error import ConfigurationErrorCode
from lclang.lang.ast import LclConstant, LclFormattedValue, LclJoinedString, LclName, LclStringText


def read_static_target(
    target: str | LclJoinedString,
) -> str | ConfigurationErrorCode | None:
    """Read literal text and file magic already expanded to strings by the parser.

    :param target: Original directive target, without evaluating its fields.
    :returns: Text, a missing-context code or None for a dynamic expression.
    """
    if isinstance(target, str):
        return target
    parts: list[str] = []
    needs_context = False
    for part in target.values:
        if isinstance(part, LclStringText):
            parts.append(part.text)
            continue
        if (
            not isinstance(part, LclFormattedValue)
            or part.conversion not in (None, "s")
            or part.format_spec is not None
            or part.debug
        ):
            return None
        expression = part.expression
        if isinstance(expression, LclName) and expression.identifier in ("__dir__", "__file__"):
            needs_context = True
            continue
        if not isinstance(expression, LclConstant) or type(expression.value) is not str:
            return None
        parts.append(expression.value)
    if needs_context:
        return ConfigurationErrorCode.E42_SOURCE_CONTEXT_REQUIRED
    return "".join(parts)


def resolve_target(
    declaration: ConfigImport | ConfigUsing,
    occurrence: ImportResolution,
    owner: Path | None,
    targets: DynamicTargets,
) -> tuple[ImportResolution, ConfigurationErrorCode | None]:
    """Resolve a static path or read the host's selection for this occurrence.

    :param declaration: Parsed import or using directive.
    :param occurrence: Its initial unresolved state in this expansion.
    :param owner: Absolute path of the enclosing document, if available.
    :param targets: Host-provided choices for dynamic expressions.
    :returns: Physical target for catalog lookup, or a diagnostic for an undecidable site.
    """
    target = read_static_target(declaration.target)
    if target is None:
        return targets.resolve(occurrence)
    if isinstance(target, ConfigurationErrorCode):
        return occurrence, target
    if not target:
        return (
            replace(occurrence, status="invalid"),
            ConfigurationErrorCode.E24_USING_TARGET_MUST_EVALUATE_TO_NON_EMPTY_TEXT,
        )
    path = Path(target.removeprefix("__dir__/"))
    if path.suffix != ".lclcfg":
        return (
            replace(occurrence, status="invalid"),
            ConfigurationErrorCode.E24_USING_TARGET_MUST_END_IN_LCLCFG,
        )
    if not path.is_absolute():
        if owner is None:
            return occurrence, ConfigurationErrorCode.E42_SOURCE_CONTEXT_REQUIRED
        path = owner.parent / path
    return replace(occurrence, target_path=str(normalize_path(path))), None

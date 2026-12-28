"""Parser for version metadata, colon definitions, and using declarations.

Defines ``parse_config``, ``parse_document``, ``parse_declaration``,
``parse_definition``, ``select_config_origin`` and ``normalize_source_path``.
"""

from __future__ import annotations

from os.path import abspath
from pathlib import Path

from lclang.config.config_document import ConfigDeclaration, ConfigDefinition, ConfigDocument
from lclang.config.declaration_parser import (
    following_boundary,
    parse_using,
    parse_version,
    validate_definition_name,
)
from lclang.config.expression_adapter import parse_config_expression
from lclang.config.import_parser import parse_import
from lclang.config.logical_line import LogicalLine, scan_logical_lines
from lclang.config.source_coordinate import advance_position
from lclang.error import ConfigurationErrorCode, LclConfigError
from lclang.error.configuration_exception import LclConfigSyntaxError, LclConfigVersionError
from lclang.error.exception_base import LclValidationError
from lclang.error.operation_guard import guard_failure
from lclang.error.verbose_diagnostic import internal_masked_scope
from lclang.lang.common.identifiers import SourceName, VarName
from lclang.lang.common.source_location import SourceOrigin
from lclang.utils.binding_mask import split_masked_name


@guard_failure(LclConfigError, ConfigurationErrorCode.E11_CONFIG_PARSING_NATIVE_FAILURE)
def parse_config(
    text: str,
    *,
    source_name: str = "<memory>",
    source_path: str | Path | None = None,
) -> ConfigDocument:
    """Parse one unresolved Unicode configuration source.

    :param text: Complete `.lclcfg` source text.
    :param source_name: Non-empty diagnostic display name.
    :param source_path: Optional physical path enabling eager file magic.
    :returns: Immutable source-ordered configuration document.
    :raises LclValidationError: If arguments have unsupported public types.
    :raises LclValidationError: If the source name is empty.
    :raises LclConfigSyntaxError: If declarations or expressions are malformed.
    :raises LclConfigVersionError: If version metadata is invalid.

    .. note::
       Supplying a path enables magic but never causes file I/O.
    """
    return parse_document(text, select_config_origin(text, source_name, source_path))


def select_config_origin(
    text: str, source_name: str, source_path: str | Path | None, *, editing: bool = False
) -> SourceOrigin:
    """Validate document inputs for strict and editor entry points.

    :param text: Complete configuration text.
    :param source_name: Diagnostic display name.
    :param source_path: Optional file identity for magic identifiers.
    :param editing: Normalize an editor path without probing the filesystem.
    :returns: Source identity for all declarations in this document.
    :raises LclValidationError: If a document argument is invalid.
    """
    if not isinstance(text, str):
        raise LclValidationError(
            "config text must be a string",
            code=ConfigurationErrorCode.E11_CONFIG_TEXT_MUST_BE_A_STRING,
        )
    if not isinstance(source_name, str):
        raise LclValidationError(
            "config source name must be a string",
            code=ConfigurationErrorCode.E11_CONFIG_TEXT_MUST_BE_A_STRING,
        )
    if not source_name:
        raise LclValidationError(
            "config source name cannot be empty",
            code=ConfigurationErrorCode.E11_CONFIG_SOURCE_NAME_CANNOT_BE_EMPTY,
        )
    path = normalize_source_path(source_path, editing=editing)
    return SourceOrigin(SourceName(str.__str__(source_name) if editing else source_name), path)


@guard_failure(LclConfigError, ConfigurationErrorCode.E11_CONFIG_PARSING_NATIVE_FAILURE)
def parse_document(text: str, origin: SourceOrigin) -> ConfigDocument:
    """Parse text whose final origin was already selected by a loader.

    :param text: Complete Unicode configuration text.
    :param origin: Stable physical or synthetic origin.
    :returns: Immutable parsed document.
    :raises LclConfigSyntaxError: If any declaration is malformed.
    :raises LclConfigVersionError: If metadata is late or unsupported.

    .. note::
       Duplicate definitions remain ordered declarations for expansion.
    """
    declarations: list[ConfigDeclaration] = []
    version = 1
    for index, line in enumerate(scan_logical_lines(text, origin)):
        item = parse_declaration(line, len(declarations), first=index == 0)
        if isinstance(item, int):
            version = item
        else:
            declarations.append(item)
    return ConfigDocument(origin, version, tuple(declarations))


def parse_declaration(
    line: LogicalLine, ordinal: int, *, first: bool, editing: bool = False
) -> ConfigDeclaration | int:
    """Dispatch one complete logical line under the strict declaration grammar.

    :param line: Original-width logical line and source extent.
    :param ordinal: Next declaration ordinal, excluding version metadata.
    :param first: Whether this line is the first meaningful one in the file.
    :param editing: Preserve unresolved file magic in pathless editor directives.
    :returns: A declaration or the selected language version.
    :raises LclConfigSyntaxError: If the declaration is malformed.
    :raises LclConfigVersionError: If version metadata is late or invalid.
    """
    origin = line.span.origin
    stripped = line.text.lstrip(" \t\f")
    leading = len(line.text) - len(stripped)
    if stripped.startswith("__LCL_VERSION__"):
        if not first:
            raise LclConfigVersionError(
                "version metadata must be first",
                span=line.span,
                code=ConfigurationErrorCode.E11_VERSION_METADATA_MUST_BE_FIRST,
            )
        return parse_version(line, leading, origin)
    using_end = 6 if stripped.startswith("using?") else 5
    import_end = 7 if stripped.startswith("import?") else 6
    defer = editing and origin.path is None
    if stripped.startswith("using") and following_boundary(stripped, using_end):
        return parse_using(line, leading, ordinal, origin, defer_magic=defer)
    if stripped.startswith("import") and following_boundary(stripped, import_end):
        return parse_import(line, leading, ordinal, origin, defer_magic=defer)
    return parse_definition(line, leading, ordinal, origin)


@guard_failure(LclConfigError, ConfigurationErrorCode.E11_CONFIG_PARSING_NATIVE_FAILURE)
def parse_definition(
    line: LogicalLine,
    leading: int,
    ordinal: int,
    origin: SourceOrigin,
) -> ConfigDefinition:
    """Parse one colon definition and its complete LCL expression.

    :param line: Logical declaration text and span.
    :param leading: Horizontal indentation before the name.
    :param ordinal: Declaration position in the document.
    :param origin: Owning source origin.
    :returns: Immutable parsed definition.
    :raises LclConfigSyntaxError: If name, separator, or expression is invalid.

    .. note::
       The first colon separates the already-validated binding from its RHS.
    """
    first_line = line.text.splitlines(keepends=False)[0]
    colon = first_line.find(":", leading)
    if colon < 0:
        raise LclConfigSyntaxError(
            "definition requires colon",
            span=line.span,
            code=ConfigurationErrorCode.E11_DEFINITION_REQUIRES_COLON,
        )
    raw_name = first_line[leading:colon].strip(" \t\f")
    try:
        name, masked = split_masked_name(raw_name)
    except LclValidationError as error:
        raise LclConfigSyntaxError(
            "invalid config definition name",
            span=line.span,
            code=error.code,
        ) from error
    validate_definition_name(name, line, origin)
    expression_text = line.text[colon + 1 :]
    if not expression_text.strip():
        raise LclConfigSyntaxError(
            "definition requires an expression",
            span=line.span,
            code=ConfigurationErrorCode.E11_DEFINITION_REQUIRES_AN_EXPRESSION,
        )
    start = advance_position(line.start, line.text[: colon + 1])
    with internal_masked_scope(masked):
        expression = parse_config_expression(
            expression_text, origin=origin, start=start, snapshot=line.span.snapshot
        )
    return ConfigDefinition(VarName(name), expression, line.span, ordinal, masked)


@guard_failure(LclConfigError, ConfigurationErrorCode.E11_CONFIG_PARSING_NATIVE_FAILURE)
def normalize_source_path(source_path: str | Path | None, *, editing: bool = False) -> Path | None:
    """Normalize optional file-backed parsing identity without reading it.

    :param source_path: Optional path-like public argument.
    :param editing: Keep symlinks and other filesystem details unresolved for editors.
    :returns: Canonical absolute path or ``None``.
    :raises LclValidationError: If the argument is not text or a Path.
    :raises LclValidationError: If its suffix is not exactly `.lclcfg`.

    .. note::
       Canonicalization uses non-strict resolution and performs no read.
    """
    if source_path is None:
        return None
    if not isinstance(source_path, (str, Path)):
        raise LclValidationError(
            "config source path must be text or Path",
            code=ConfigurationErrorCode.E11_CONFIG_TEXT_MUST_BE_A_STRING,
        )
    path = Path(abspath(source_path)) if editing else Path(source_path).resolve(strict=False)
    if path.suffix != ".lclcfg":
        raise LclValidationError(
            "config source path must end in .lclcfg",
            code=ConfigurationErrorCode.E11_CONFIG_SOURCE_PATH_MUST_END_IN_LCLCFG,
        )
    return path

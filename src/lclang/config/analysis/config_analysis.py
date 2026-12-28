"""Analyze configuration source snapshots without a loader or evaluator.

Defines ``analyze_config``, ``select_config`` and ``check_limits``.
"""

from dataclasses import replace
from pathlib import Path

from lclang.config.analysis.config_analysis_result import ConfigAnalysisResult, build_config_result
from lclang.config.analysis.config_schema import ConfigSchema
from lclang.config.analysis.config_sources import ConfigSources, snapshot_sources
from lclang.config.analysis.declaration_inference import infer_definitions
from lclang.config.analysis.expanded_declarations import get_expansions, join_path
from lclang.config.analysis.expansion_index import index_expansion
from lclang.config.analysis.import_graph import ImportGraph
from lclang.config.document_parser import normalize_source_path
from lclang.config.loading_limit import ConfigLoadLimits
from lclang.config.tolerant_parser import (
    ConfigSourceTokens,
    get_config_document,
    get_config_fragments,
    parse_config_tolerant,
)
from lclang.error import (
    AnalysisDiagnostic,
    ConfigurationErrorCode,
    LanguageErrorCode,
    LclValidationError,
)
from lclang.lang.analysis.analysis_document import AnalysisDocument
from lclang.lang.analysis.analysis_options import (
    AnalysisOptions,
    get_standard_catalog,
    resolve_options,
)
from lclang.lang.analysis.expression_analysis import collect_declarations
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.type_inference import infer_expression
from lclang.lang.engine.parser.tolerant_parse_result import TolerantParseResult, get_source_tokens
from lclang.lang.types import TypeSnapshot


def select_config(
    text: str | TolerantParseResult,
    source_name: str,
    source_path: str | Path | None,
    revision: str,
) -> TolerantParseResult:
    """Parse text once or reuse a matching editor snapshot.

    :param text: Original configuration or an editor parse of it.
    :param source_name: Display name, inherited when the default is supplied.
    :param source_path: Physical path, inherited when omitted.
    :param revision: Revision, inherited when empty.
    :returns: The snapshot to analyze without changing its source coordinates.
    :raises LclValidationError: If a supplied snapshot or its identity is incompatible.
    """
    if not isinstance(text, TolerantParseResult):
        return parse_config_tolerant(
            text, source_name=source_name, source_path=source_path, revision=revision
        )
    if text.kind != "config":
        raise LclValidationError(
            "expected a configuration document",
            code=LanguageErrorCode.E56_WRONG_DOCUMENT_KIND,
        )
    if not isinstance(get_source_tokens(text), ConfigSourceTokens):
        raise LclValidationError(
            "configuration syntax must retain the parsed source evidence",
            code=LanguageErrorCode.E56_INVALID_ANALYSIS_ARGUMENT,
        )
    if (
        type(revision) is not str
        or revision not in ("", text.revision)
        or not isinstance(source_name, str)
        or str.__str__(source_name) not in ("<memory>", text.origin.name)
        or (
            source_path is not None
            and normalize_source_path(source_path, editing=True) != text.origin.path
        )
    ):
        raise LclValidationError(
            "source identity or revision differs from the parsed configuration",
            code=LanguageErrorCode.E56_CONFLICTING_DOCUMENT_METADATA,
        )
    return text


def check_limits(
    syntax: TolerantParseResult,
    count: int,
    limits: ConfigLoadLimits,
) -> AnalysisDiagnostic | None:
    """Check the two ceilings applicable to the single root source.

    :param syntax: Parsed root document.
    :param count: Number of complete and incomplete declarations.
    :param limits: Validated source budgets.
    :returns: The first limit violation, if present.
    """
    if len(syntax.source.text) > limits.max_characters:
        code = ConfigurationErrorCode.E23_CONFIG_CHARACTER_LIMIT_EXCEEDED
        message = "Configuration character limit exceeded."
    elif count > limits.max_declarations:
        code = ConfigurationErrorCode.E23_CONFIG_DECLARATION_LIMIT_EXCEEDED
        message = "Configuration declaration limit exceeded."
    else:
        return None
    return AnalysisDiagnostic(code, "error", message, syntax.document.span, document_id=0)


def analyze_config(
    text: str | TolerantParseResult,
    *,
    environment: TypeSnapshot | None = None,
    schema: ConfigSchema | None = None,
    sources: ConfigSources | None = None,
    options: AnalysisOptions | None = None,
    source_name: str = "<memory>",
    source_path: str | Path | None = None,
    revision: str = "",
    limits: ConfigLoadLimits | None = None,
) -> ConfigAnalysisResult:
    """Analyze one configuration revision without loading files or evaluating values.

    :param text: Configuration text or its parsed editor snapshot.
    :param environment: Frozen host declarations with no runtime values.
    :param schema: Optional rules for effective configuration paths.
    :param sources: In-memory source text and explicit absences, never a file loader.
    :param options: Static analysis policy shared with expression analysis.
    :param source_name: Display name for raw text.
    :param source_path: Optional document path for source locations and file magic.
    :param revision: Host revision, inherited for existing snapshots when empty.
    :param limits: Maximum depth, distinct sources, characters and declarations.
    :returns: Immutable symbols, expression types, references, diagnostics and directives.
    :raises LclValidationError: If an argument or document identity is invalid.
    """
    policy = resolve_options(environment, options)
    if (schema is not None and type(schema) is not ConfigSchema) or (
        limits is not None and type(limits) is not ConfigLoadLimits
    ):
        raise LclValidationError(
            "expected a configuration schema and loading limits",
            code=LanguageErrorCode.E56_INVALID_ANALYSIS_ARGUMENT,
        )
    catalog = snapshot_sources(sources)
    syntax = select_config(text, source_name, source_path, revision)
    path = syntax.origin.path
    if path is not None and path in catalog:
        supplied = catalog[path]
        if (
            supplied is None
            or supplied.text != syntax.source.text
            or supplied.revision != syntax.revision
        ):
            raise LclValidationError(
                "the source catalog conflicts with the root revision",
                code=ConfigurationErrorCode.E42_DUPLICATE_DOCUMENT,
            )
    document = get_config_document(syntax)
    fragments = get_config_fragments(syntax)
    count = len(document.declarations) + len(fragments)
    exceeded = check_limits(syntax, count, limits or ConfigLoadLimits())
    if exceeded:
        return ConfigAnalysisResult((AnalysisDocument(0, syntax),), (), (), (), (exceeded,), ())
    standard = get_standard_catalog() if policy.include_standard_types else None
    graph = ImportGraph(syntax, catalog, limits or ConfigLoadLimits())
    scopes = get_expansions(graph)
    index = index_expansion(graph, scopes, environment, standard)
    state = InferenceState(index.scope, collect_declarations(standard, environment), policy)
    state.diagnostics.extend(graph.diagnostics)
    imports = tuple(graph.edges.values())
    unresolved = tuple(
        replace(
            item,
            alias=(
                join_path(scopes[owner].prefix, item.alias)
                if item.alias
                else scopes[owner].prefix or None
            ),
        )
        for (owner, _), item in graph.edges.items()
        if item.status == "unresolved"
    )
    infer_definitions(index, state, schema, unresolved)
    for scope in scopes:
        state.document_id = scope.document.document_id
        for fragment in get_config_fragments(scope.document.syntax):
            state.masked = join_path(scope.prefix, fragment.name) in index.masked_names
            for root in fragment.fragments:
                infer_expression(state, root)
    return build_config_result(tuple(graph.documents), state, imports)

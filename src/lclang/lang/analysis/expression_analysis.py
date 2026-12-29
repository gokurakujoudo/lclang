"""Synchronous, non-executing expression analysis.

Defines ``analyze_expression``, ``select_expression``, ``collect_declarations``,
``build_result`` and ``resolve_expression_scope``.
"""

from dataclasses import replace

from lclang.error import LanguageErrorCode, LclValidationError
from lclang.lang.analysis.analysis_document import AnalysisDocument
from lclang.lang.analysis.analysis_options import (
    AnalysisOptions,
    get_standard_catalog,
    resolve_options,
)
from lclang.lang.analysis.analysis_result import AnalysisResult, attach_queries
from lclang.lang.analysis.fragment_scopes import infer_fragments, visit_fragments
from lclang.lang.analysis.function_inference import prepare_functions
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.query_index import freeze_query_index
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.common.language_version import LCL_V1, LanguageVersion
from lclang.lang.common.source_location import SourceOrigin
from lclang.lang.engine.parser.tolerant_parse_result import (
    TolerantParseResult,
    get_expression_fragments,
    get_source_tokens,
)
from lclang.lang.engine.parser.tolerant_parser import parse_expression_tolerant
from lclang.lang.stdlib.standard_types import resolve_standard_members
from lclang.lang.types import TypeDeclaration, TypeSnapshot
from lclang.lang.types.type_snapshot import get_inferred_names


def analyze_expression(
    text: str | TolerantParseResult,
    *,
    environment: TypeSnapshot | None = None,
    options: AnalysisOptions | None = None,
    origin: SourceOrigin | None = None,
    version: LanguageVersion = LCL_V1,
    revision: str = "",
) -> AnalysisResult:
    """Index and infer one expression without reading or calling runtime bindings.

    :param text: Original source or an existing expression syntax snapshot.
    :param environment: Frozen host types that take precedence over standard names.
    :param options: Optional analysis switches.
    :param origin: Diagnostic source for new text. An existing origin must agree.
    :param version: Supported LCL grammar version.
    :param revision: Host revision, inherited from parsed input when empty.
    :returns: Immutable evidence and diagnostics for this source revision.
    :raises LclValidationError: If metadata conflicts or an input has the wrong type.
    """
    policy = resolve_options(environment, options)
    syntax = select_expression(text, origin, version, revision)
    standard = get_standard_catalog() if policy.include_standard_types else None
    scope, iterations = resolve_expression_scope(syntax, environment, standard)
    roots = scope.roots
    state = InferenceState(scope, collect_declarations(standard, environment), policy)
    prepare_functions(state, roots, {})
    infer_fragments(state, roots, iterations)
    return build_result(syntax, state)


def resolve_expression_scope(
    syntax: TolerantParseResult, environment: TypeSnapshot | None, standard: TypeSnapshot | None
) -> tuple[SymbolIndex, dict[int, Symbol]]:
    """Resolve complete and recovered expressions using their original token positions.

    :param syntax: Expression revision selected by the caller.
    :param environment: Host bindings available to the expression.
    :param standard: Standard bindings selected by the analysis options.
    :returns: Frozen references and the iteration targets needed for type inference.
    """
    resolver = ScopeResolver(get_source_tokens(syntax), 0, environment, standard, None, None)
    resolver.select_bindings({})
    roots = get_expression_fragments(syntax)
    iterations = visit_fragments(resolver, syntax, roots)
    return resolver.freeze(roots), iterations


def select_expression(
    text: str | TolerantParseResult,
    origin: SourceOrigin | None,
    version: LanguageVersion,
    revision: str,
) -> TolerantParseResult:
    """Check metadata before reusing a parsed expression.

    :param text: Raw text or existing editor syntax.
    :param origin: Optional source identity.
    :param version: Expected grammar version.
    :param revision: Empty to inherit the stored revision.
    :returns: The original editor snapshot or newly parsed text.
    :raises LclValidationError: If the kind, version or metadata conflicts.
    """
    if not isinstance(text, TolerantParseResult):
        return parse_expression_tolerant(text, origin=origin, version=version, revision=revision)
    if text.kind != "expression":
        raise LclValidationError(
            "expected an expression document", code=LanguageErrorCode.E56_WRONG_DOCUMENT_KIND
        )
    if version is not LCL_V1:
        raise LclValidationError(
            "unsupported LCL language version",
            code=LanguageErrorCode.E21_UNSUPPORTED_LCL_LANGUAGE_VERSION,
        )
    if (
        type(revision) is not str
        or revision not in ("", text.revision)
        or (origin is not None and (type(origin) is not SourceOrigin or origin != text.origin))
    ):
        raise LclValidationError(
            "origin or revision differs from the parsed expression",
            code=LanguageErrorCode.E56_CONFLICTING_DOCUMENT_METADATA,
        )
    return text


def collect_declarations(
    standard: TypeSnapshot | None, environment: TypeSnapshot | None
) -> dict[str, TypeDeclaration]:
    """Overlay host type declarations without creating any runtime bindings.

    :param standard: Optional standard type catalog.
    :param environment: Optional host snapshot.
    :returns: A fresh lookup table for this analysis.
    """
    declarations = dict(standard.declarations) if standard else {}
    if environment:
        inferred = get_inferred_names(environment)
        for name, declaration in environment.declarations.items():
            if name not in inferred or name not in declarations:
                declarations[name] = declaration
    resolve_standard_members(declarations)
    return declarations


def build_result(syntax: TolerantParseResult, state: InferenceState) -> AnalysisResult:
    """Freeze the semantic evidence for one document in source order.

    :param syntax: Original editor snapshot.
    :param state: Completed inference pass.
    :returns: Independent result for the public queries.
    """
    syntax_issues = tuple(replace(issue, document_id=0) for issue in syntax.diagnostics)
    result = AnalysisResult(
        (AnalysisDocument(0, syntax),),
        tuple(state.symbols),
        tuple(
            sorted(
                state.expressions.values(),
                key=lambda item: (item.span.start.offset, -item.span.end.offset),
            )
        ),
        tuple(sorted(state.references.values(), key=lambda ref: ref.span.start.offset)),
        (*syntax_issues, *state.diagnostics),
    )
    query = freeze_query_index(
        state.scope,
        state.symbols,
        state.declarations,
        state.expressions,
        state.expected_types,
        state.calls,
    )
    return attach_queries(result, (query,))

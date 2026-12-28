"""Index configuration declarations before resolving expression references.

Defines ``DefinitionSite``, ``DeclarationIndex``, ``get_definition_kind`` and ``index_config``.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from lclang.config.config_document import ConfigDefinition, ConfigDocument, ConfigImport
from lclang.config.tolerant_parser import ConfigFragment
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.ast import LclAstNode, LclFunction
from lclang.lang.common.binding_declaration import get_override_marker, is_frame_proxy
from lclang.lang.common.override_marker import RUNTIME_OVERRIDE
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.engine.lexer.source_tokens import SourceTokens
from lclang.lang.types import TypeSnapshot


@dataclass(frozen=True, slots=True)
class DefinitionSite:
    """Record a configuration definition independently of subsequent overrides.

    :param symbol: Identity of this declaration.
    :param expression: Original parsed expression for later analysis.
    :param ordinal: Zero-based position among all declarations, including directives.
    :param name_spans: Physical ranges for the successive binding segments.
    """

    symbol: Symbol
    expression: LclAstNode
    ordinal: int
    name_spans: tuple[SourceSpan, ...]


@dataclass(frozen=True, slots=True)
class DeclarationIndex:
    """Keep declaration history and expose the effective definitions for one file.

    :param scope: Resolved references, local scopes and selected global bindings.
    :param declarations: Definitions in source order, including replaced definitions.
    :param effective: Last definition of each exact spelling before host fallback.
    """

    scope: SymbolIndex
    declarations: tuple[DefinitionSite, ...]
    effective: Mapping[str, DefinitionSite]

    @property
    def masked_names(self) -> frozenset[str]:
        """Retain privacy markers across overrides.

        :returns: Exact names masked by any declaration or catalog.
        """
        return self.scope.masked_names


def get_definition_kind(node: LclAstNode) -> str:
    """Classify a declaration without running its expression.

    :param node: Complete right-hand expression.
    :returns: Binding kind for scope selection.
    """
    if is_frame_proxy(node):
        return "proxy"
    if get_override_marker(node) is RUNTIME_OVERRIDE:
        return "runtime"
    return "function" if isinstance(node, LclFunction) else "definition"


def index_config(
    document: ConfigDocument,
    *,
    source: SourceTokens,
    document_id: int = 0,
    environment: TypeSnapshot | None = None,
    standard_types: TypeSnapshot | None = None,
    parent_id: int | None = None,
    introduction_span: SourceSpan | None = None,
    fragments: tuple[ConfigFragment, ...] = (),
    include_import_aliases: bool = False,
) -> DeclarationIndex:
    """Collect all local definitions, then resolve every use against the final names.

    Directives retain their positions in the ordinal sequence. This pass does
    not follow paths, open documents or evaluate directive targets.

    :param document: Unresolved configuration parsed from the same source.
    :param source: Configuration tokens containing the physical name ranges.
    :param document_id: Instance number assigned by the caller.
    :param environment: Host declarations without their values.
    :param standard_types: Optional default binding catalog.
    :param parent_id: Introducing document instance, if any.
    :param introduction_span: Source range of the introduction in the parent.
    :param fragments: Partial definitions with reliable names and usable expressions.
    :param include_import_aliases: Keep source namespaces whose targets are still open.
    :returns: Declaration history, selected definitions and their expression scopes.
    """
    resolver = ScopeResolver(
        source, document_id, environment, standard_types, parent_id, introduction_span
    )
    sites: list[DefinitionSite] = []
    effective: dict[str, DefinitionSite] = {}
    for declaration in document.declarations:
        if not isinstance(declaration, ConfigDefinition):
            continue
        expression = declaration.expression
        spans = resolver.get_name_spans(declaration.span.start.offset, expression.span.start.offset)
        location = SourceSpan(document.origin, spans[0].start, spans[-1].end)
        symbol = resolver.add_symbol(
            declaration.name, get_definition_kind(expression), location, declaration.masked
        )
        site = DefinitionSite(symbol, expression, declaration.ordinal, spans)
        sites.append(site)
        effective[declaration.name] = site

    bindings = {name: site.symbol for name, site in effective.items()}
    for fragment in fragments:
        name = fragment.name
        start = fragment.span.start.offset
        segments = resolver.get_name_spans(start, fragment.span.end.offset)
        location = SourceSpan(document.origin, segments[0].start, segments[name.count(".")].end)
        provisional = resolver.add_symbol(name, "incomplete", location, fragment.masked)
        previous = effective.get(name)
        if previous is None or previous.name_spans[0].start.offset < start:
            bindings[name] = provisional
            effective.pop(name, None)
    if include_import_aliases:
        for directive in document.declarations:
            if isinstance(directive, ConfigImport) and directive.alias not in bindings:
                alias = directive.alias
                segments = resolver.get_name_spans(
                    directive.span.start.offset, directive.span.end.offset
                )
                first = segments[-1 - alias.count(".")]
                location = SourceSpan(document.origin, first.start, segments[-1].end)
                bindings[alias] = resolver.add_symbol(alias, "proxy", location)
    resolver.select_bindings(bindings)
    roots = tuple(site.expression for site in sites) + tuple(
        node for fragment in fragments for node in fragment.fragments
    )
    for root in roots:
        resolver.visit(root, {})
    return DeclarationIndex(resolver.freeze(roots), tuple(sites), MappingProxyType(effective))

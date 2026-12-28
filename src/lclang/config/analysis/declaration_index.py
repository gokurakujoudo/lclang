"""Index configuration declarations before resolving expression references.

Defines ``DefinitionSite``, ``DeclarationIndex``, ``get_definition_kind``,
``add_definition`` and ``index_config``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from lclang.config.config_document import ConfigDefinition, ConfigDocument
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
    :param iterations: Target symbols for complete inputs of unfinished comprehensions.
    :param local_bindings: Unqualified aliases visible inside each physical source.
    """

    scope: SymbolIndex
    declarations: tuple[DefinitionSite, ...]
    effective: Mapping[str, DefinitionSite]
    iterations: Mapping[int, Symbol] = field(default_factory=lambda: MappingProxyType({}))
    local_bindings: tuple[Mapping[str, Symbol], ...] = ()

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


def add_definition(
    resolver: ScopeResolver, declaration: ConfigDefinition, name: str
) -> DefinitionSite:
    """Create a binding with a physical span and an optionally qualified name.

    :param resolver: Identifier ranges for the declaring document.
    :param declaration: Parsed value declaration.
    :param name: Path after all enclosing aliases have been applied.
    :returns: Site of one occurrence, independent of later definitions.
    """
    expression = declaration.expression
    spans = resolver.get_name_spans(declaration.span.start.offset, expression.span.start.offset)
    location = SourceSpan(declaration.span.origin, spans[0].start, spans[-1].end)
    symbol = resolver.add_symbol(
        name, get_definition_kind(expression), location, declaration.masked
    )
    return DefinitionSite(symbol, expression, declaration.ordinal, spans)


def index_config(
    document: ConfigDocument,
    *,
    source: SourceTokens,
    document_id: int = 0,
    environment: TypeSnapshot | None = None,
    standard_types: TypeSnapshot | None = None,
    parent_id: int | None = None,
    introduction_span: SourceSpan | None = None,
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
        site = add_definition(resolver, declaration, declaration.name)
        sites.append(site)
        effective[declaration.name] = site
    resolver.select_bindings({name: site.symbol for name, site in effective.items()})
    roots = tuple(site.expression for site in sites)
    for root in roots:
        resolver.visit(root, {})
    return DeclarationIndex(resolver.freeze(roots), tuple(sites), MappingProxyType(effective))

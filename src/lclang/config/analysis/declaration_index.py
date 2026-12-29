"""Index configuration declarations before resolving expression references.

Defines ``DefinitionSite``, ``DeclarationIndex``, ``get_definition_kind``,
and ``add_definition``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from lclang.config.config_document import ConfigDefinition
from lclang.lang.analysis.scope_resolution import ScopeResolver
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.ast import LclAstNode, LclFunction
from lclang.lang.common.binding_declaration import get_override_marker, is_frame_proxy
from lclang.lang.common.override_marker import RUNTIME_OVERRIDE
from lclang.lang.common.source_location import SourceSpan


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

"""Hygienic qualification of independently expanded configuration subtrees.

Defines ``qualify_import``, ``qualify_expression``.
"""

from dataclasses import replace

from lclang.config.config_document import ConfigDefinition
from lclang.config.name_rewriting import rewrite_names
from lclang.error import ConfigurationErrorCode, LclConfigError
from lclang.error.operation_guard import guard_failure
from lclang.lang.ast import LclAstNode, LclName
from lclang.lang.common.identifiers import VarName
from lclang.lang.common.source_location import SourceSpan
from lclang.lang.runtime.dependency.ast_dependency_analysis import analyze_dependencies


@guard_failure(LclConfigError, ConfigurationErrorCode.E11_CONFIG_PARSING_NATIVE_FAILURE)
def qualify_import(
    definitions: list[ConfigDefinition], namespace_names: set[str], alias: str
) -> tuple[list[ConfigDefinition], set[str]]:
    """Prefix an independently validated subtree and its local free references.

    :param definitions: Chronological definitions belonging to this occurrence.
    :param namespace_names: Explicit namespaces inside the subtree.
    :param alias: Validated destination qualified namespace.
    :returns: Qualified occurrences and explicit namespace reservations.
    """
    roots = {str(item.name).split(".", 1)[0] for item in definitions}
    roots.update(name.split(".", 1)[0] for name in namespace_names)
    output: list[ConfigDefinition] = []
    for definition in definitions:
        free = {
            (str(reference.name), reference.span)
            for reference in analyze_dependencies(definition.expression)
            if str(reference.name).split(".", 1)[0] in roots
        }
        output.append(
            replace(
                definition,
                name=VarName(f"{alias}.{definition.name}"),
                expression=qualify_expression(definition.expression, free, alias),
            )
        )
    return output, {alias, *(f"{alias}.{name}" for name in namespace_names)}


@guard_failure(LclConfigError, ConfigurationErrorCode.E11_CONFIG_PARSING_NATIVE_FAILURE)
def qualify_expression(
    node: LclAstNode, free: set[tuple[str, SourceSpan]], alias: str
) -> LclAstNode:
    """Rewrite selected free name nodes without capturing lexical bindings.

    :param node: Semantic AST retaining its physical source spans.
    :param free: Scope-aware free occurrences belonging to local defined roots.
    :param alias: Destination namespace prefix.
    :returns: Immutable equivalent AST using flat qualified name references.
    """

    def qualify_name(name: LclName) -> LclName:
        """Prefix a reference if dependency analysis found it free.

        :param name: Name at its original occurrence.
        :returns: Original local name or qualified free name.
        """
        if (str(name.identifier), name.span) in free:
            return replace(name, identifier=VarName(f"{alias}.{name.identifier}"))
        return name

    return rewrite_names(node, qualify_name)

"""Expand one configuration tree using the source cache supplied by the loader.

Defines ``ConfigExpansion``.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from lclang.config.config_document import ConfigDefinition, ConfigImport, ConfigUsing
from lclang.config.config_source import LoadedConfigSource, ResolvedConfigSource, resolve_using_path
from lclang.config.import_qualification import qualify_import
from lclang.config.loaded_config import Config
from lclang.config.loading_limit import ConfigLoadLimits
from lclang.config.target_evaluation import evaluate_using_target
from lclang.error import ConfigurationErrorCode
from lclang.error.configuration_exception import (
    LclConfigCycleError,
    LclConfigLimitError,
    LclConfigUsingError,
)
from lclang.error.diagnostic_records import ConfigLoadFrame
from lclang.error.exception_base import LclValidationError
from lclang.error.loading_context import derive_loading_error
from lclang.error.verbose_loading import scope_loading_route


@dataclass(slots=True)
class ConfigExpansion:
    """Keep placement counts and overrides local to one load.

    :param source_for: Retrieve a parsed child from the loader's shared cache.
    :param limits: Depth and placement policy for this tree.
    :param overrides: Snapshot used to evaluate each introduction target.
    :param placements: Internal count of documents entered, including the root.
       Starts at zero and cannot be supplied by the caller.
    """

    source_for: Callable[[Path, ResolvedConfigSource], Awaitable[LoadedConfigSource]]
    limits: ConfigLoadLimits
    overrides: Mapping[str, object]
    placements: int = field(default=0, init=False)

    async def expand_document(
        self,
        loaded: LoadedConfigSource,
        stack: tuple[str, ...],
        depth: int,
        output: list[ConfigDefinition],
        namespaces: set[str],
    ) -> None:
        """Expand one document and visit its children in source order.

        :param loaded: Resolved document about to enter this tree.
        :param stack: Active source identities, excluding the current document.
        :param depth: Distance from the root, counting the root as one.
        :param output: Definitions in the current namespace.
        :param namespaces: Alias reservations for the current namespace.
        :raises LclConfigCycleError: If the source is an active ancestor.
        :raises LclConfigLimitError: If depth or placement count exceeds the limit.
        :raises LclValidationError: If a declaration is invalid.
        :raises LclConfigError: If resolving or expanding a child fails.
        """
        if depth > self.limits.max_depth:
            raise LclConfigLimitError(
                "config using depth limit exceeded",
                code=ConfigurationErrorCode.E23_CONFIG_USING_DEPTH_LIMIT_EXCEEDED,
            )
        identity = loaded.source.identity
        if identity in stack:
            start = stack.index(identity)
            cycle = (*stack[start:], identity)
            raise LclConfigCycleError(
                "config using cycle: " + " -> ".join(cycle),
                code=ConfigurationErrorCode.E23_CONFIG_USING_CYCLE_JOIN_CYCLE,
            )
        limit = self.limits.max_placements
        if limit is not None and self.placements >= limit:
            raise LclConfigLimitError(
                "config placement limit exceeded",
                code=ConfigurationErrorCode.E23_CONFIG_PLACEMENT_LIMIT_EXCEEDED,
            )
        self.placements += 1
        active = (*stack, identity)
        for declaration in loaded.document.declarations:
            if isinstance(declaration, ConfigDefinition):
                output.append(declaration)
                continue
            if not isinstance(declaration, (ConfigUsing, ConfigImport)):
                raise LclValidationError(
                    "unsupported config loading declaration",
                    code=ConfigurationErrorCode.E23_DECLARATION_TYPE,
                )
            target_text: str | None = None
            with scope_loading_route(ConfigLoadFrame(loaded.document.origin, declaration.span)):
                try:
                    target_text = await evaluate_using_target(
                        declaration, output, self.overrides, namespace_names=frozenset(namespaces)
                    )
                    target = resolve_using_path(target_text, loaded.source)
                    try:
                        child = await self.source_for(target, loaded.source)
                    except LclConfigUsingError as error:
                        if declaration.optional and isinstance(error.__cause__, FileNotFoundError):
                            continue
                        raise
                    if isinstance(declaration, ConfigImport):
                        isolated: list[ConfigDefinition] = []
                        child_namespaces: set[str] = set()
                        await self.expand_document(
                            child, active, depth + 1, isolated, child_namespaces
                        )
                        Config(
                            child.document.version,
                            child.document.origin,
                            tuple(isolated),
                            namespace_names=frozenset(child_namespaces),
                        )
                        qualified, reservations = qualify_import(
                            isolated, child_namespaces, declaration.alias
                        )
                        output.extend(qualified)
                        namespaces.update(reservations)
                    else:
                        await self.expand_document(child, active, depth + 1, output, namespaces)
                except Exception as error:
                    raise derive_loading_error(
                        error,
                        ConfigLoadFrame(loaded.document.origin, declaration.span, target_text),
                    ) from error.__cause__

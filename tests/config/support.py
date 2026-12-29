"""Reusable source values for configuration subsystem tests."""

from pathlib import Path

from lclang.config import (
    ConfigLoadLimits,
    ConfigSources,
    ResolvedConfigSource,
    parse_config_tolerant,
)
from lclang.config.analysis.config_sources import snapshot_sources
from lclang.config.analysis.declaration_index import DeclarationIndex
from lclang.config.analysis.expanded_declarations import get_expansions
from lclang.config.analysis.expansion_index import index_expansion
from lclang.config.analysis.import_graph import ImportGraph
from lclang.lang.analysis.expression_analysis import collect_declarations
from lclang.lang.common.identifiers import SourceName
from lclang.lang.common.source_location import SourceOrigin, SourcePosition, SourceSpan
from lclang.lang.types import TypeSnapshot


def source_span(name: str = "test") -> SourceSpan:
    """Build one small internally consistent source span."""
    origin = SourceOrigin(SourceName(name))
    return SourceSpan(
        origin,
        SourcePosition(1, 1, 0),
        SourcePosition(1, 2, 1),
    )


class MappingResolver:
    """Resolve canonical paths from a mutable test-controlled text mapping."""

    def __init__(self, texts: dict[Path, str]) -> None:
        """Retain canonical text snapshots and initialize call counts."""
        self.texts = {path.resolve(strict=False): text for path, text in texts.items()}
        self.calls: dict[Path, int] = {}

    async def resolve(
        self,
        path: Path,
        *,
        importer: ResolvedConfigSource | None,
    ) -> ResolvedConfigSource:
        """Return mapped text or propagate the mapping's missing-key error."""
        del importer
        normalized = path
        self.calls[normalized] = self.calls.get(normalized, 0) + 1
        return ResolvedConfigSource(
            str(normalized),
            str(normalized),
            normalized,
            self.texts[normalized],
        )


def index_declarations(
    text: str,
    *,
    environment: TypeSnapshot | None = None,
    standard_types: TypeSnapshot | None = None,
    sources: ConfigSources | None = None,
) -> DeclarationIndex:
    """Inspect the production expansion just before inference assigns types."""
    syntax = parse_config_tolerant(text, source_path="root.lclcfg")
    graph = ImportGraph(syntax, snapshot_sources(sources), ConfigLoadLimits())
    index, _ = index_expansion(
        graph,
        get_expansions(graph),
        environment,
        standard_types,
        collect_declarations(standard_types, environment),
    )
    return index

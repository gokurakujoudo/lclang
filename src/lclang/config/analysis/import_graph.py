"""Walk configuration introductions using only the host's source snapshots.

Defines ``PendingImport``, ``iter_directives``, ``ImportGraph`` and ``count_declarations``.
"""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from lclang.config.analysis.config_sources import SourceCatalog
from lclang.config.analysis.import_resolution import ImportResolution, iter_imports
from lclang.config.analysis.target_resolution import resolve_target
from lclang.config.config_document import ConfigImport, ConfigUsing
from lclang.config.loading_limit import ConfigLoadLimits
from lclang.config.tolerant_parser import (
    get_config_document,
    get_config_fragments,
    parse_config_tolerant,
    reparse_config,
)
from lclang.error import AnalysisDiagnostic
from lclang.error import ConfigurationErrorCode as Code
from lclang.error.diagnostic_records import detach_diagnostic_span
from lclang.lang.analysis.analysis_document import AnalysisDocument
from lclang.lang.engine.parser.tolerant_parse_result import TolerantParseResult, get_source_tokens

# Unitless diagnostic codes identify the failure at a directive. Keep messages
# independent of source text, paths and the values used to select a target.
IMPORT_MESSAGES = {
    Code.E42_STALE_IMPORT_MAPPING: "Update the target mapping for this revision.",
    Code.E42_UNRESOLVED_TARGET: "The source for this directive is unresolved.",
    Code.E42_SOURCE_CONTEXT_REQUIRED: "Supply the path of the introducing document.",
    Code.E24_USING_TARGET_MUST_EVALUATE_TO_NON_EMPTY_TEXT: "The target is empty.",
    Code.E24_USING_TARGET_MUST_END_IN_LCLCFG: "The target must end in .lclcfg.",
    Code.E21_FILE_MISSING: "A required source is missing.",
    Code.E23_CYCLE: "This directive would introduce an ancestor again.",
    Code.E23_CONFIG_USING_DEPTH_LIMIT_EXCEEDED: "Configuration depth limit exceeded.",
    Code.E23_CONFIG_SOURCE_LIMIT_EXCEEDED: "Configuration source limit exceeded.",
    Code.E23_CONFIG_PLACEMENT_LIMIT_EXCEEDED: "Configuration placement limit exceeded.",
    Code.E23_CONFIG_CHARACTER_LIMIT_EXCEEDED: "Configuration character limit exceeded.",
    Code.E23_CONFIG_DECLARATION_LIMIT_EXCEEDED: "Configuration declaration limit exceeded.",
}


@dataclass(frozen=True, slots=True)
class PendingImport:
    """Identify one directive and its active ancestors before resolving it.

    :param parent: Document that owns the introduction.
    :param declaration: The original directive and its physical location.
    :param occurrence: Revision and expansion chain of the directive.
    :param ancestors: Source identities from the root through the owner.
    """

    parent: AnalysisDocument
    declaration: ConfigUsing | ConfigImport
    occurrence: ImportResolution
    ancestors: tuple[Path | None, ...]


def iter_directives(
    parent: AnalysisDocument,
    upstream: PendingImport | None = None,
) -> Iterator[PendingImport]:
    """Associate a parsed directive with the current expansion, in source order.

    :param parent: Document whose directives should be visited.
    :param upstream: Introduction of this document, absent for the root.
    :returns: Direct child sites with their ancestry.
    """
    chain: tuple[tuple[str, str, int], ...] = ()
    ancestors: tuple[Path | None, ...] = ()
    if upstream is not None:
        site = upstream.occurrence.site
        chain = (*site.chain, (site.source_path, site.revision, site.offset))
        ancestors = upstream.ancestors
    syntax = parent.syntax
    document = get_config_document(syntax)
    origins = (*ancestors, document.origin.path)
    for declaration, occurrence in iter_imports(document, get_source_tokens(syntax), chain):
        yield PendingImport(parent, declaration, occurrence, origins)


def count_declarations(syntax: TolerantParseResult) -> int:
    """Count valid declarations and recovered definition fragments.

    :param syntax: One parsed revision.
    :returns: Number of declarations charged against the source budget.
    """
    return len(get_config_document(syntax).declarations) + len(get_config_fragments(syntax))


class ImportGraph:
    """Keep path budgets separate from per-occurrence document identities."""

    def __init__(
        self,
        root: TolerantParseResult,
        catalog: SourceCatalog,
        limits: ConfigLoadLimits,
    ) -> None:
        """Start at a validated root and follow directives in depth-first order.

        :param root: Original root with its own character and declaration limits checked.
        :param catalog: Detached text, confirmed absences and dynamic selections.
        :param limits: Maximum depth, placements and unique source work.
        """
        self.sources = catalog.documents
        self.targets = catalog.targets
        self.limits = limits
        self.documents = [AnalysisDocument(0, root)]
        self.edges: dict[tuple[int, int], ImportResolution] = {}
        self.diagnostics: list[AnalysisDiagnostic] = []
        self.requested: set[Path | None] = {root.origin.path}
        # The catalog fixes one revision per path for this analysis only.
        self.accepted: dict[Path, TolerantParseResult] = {}
        self.characters = len(root.source.text)
        self.declarations = count_declarations(root)
        stack = list(reversed(tuple(iter_directives(self.documents[0]))))
        while stack:
            item = stack.pop()
            result, code = self.resolve(item)
            parent_id = item.parent.document_id
            self.edges[parent_id, item.declaration.ordinal] = result
            if code is not None:
                self.diagnostics.append(
                    AnalysisDiagnostic(
                        code,
                        "information" if result.status == "unresolved" else "error",
                        IMPORT_MESSAGES[code],
                        item.declaration.span,
                        document_id=parent_id,
                    )
                )
            elif result.document_id is not None:
                stack.extend(
                    reversed(tuple(iter_directives(self.documents[result.document_id], item)))
                )

    def resolve(self, item: PendingImport) -> tuple[ImportResolution, Code | None]:
        """Introduce a known target once per occurrence and charge each path once.

        :param item: Original declaration in its expansion context.
        :returns: Outcome and optional diagnostic code for the parent.
        """
        occurrence, code = resolve_target(
            item.declaration, item.occurrence, item.parent.syntax.origin.path, self.targets
        )
        if occurrence.target_path is None:
            return occurrence, code
        path = Path(occurrence.target_path)
        if path in item.ancestors:
            return replace(occurrence, status="cycle"), Code.E23_CYCLE
        failed = replace(occurrence, status="invalid")
        if path not in self.requested:
            if len(self.requested) >= self.limits.max_sources:
                return failed, Code.E23_CONFIG_SOURCE_LIMIT_EXCEEDED
            self.requested.add(path)
        if path not in self.sources:
            return occurrence, Code.E42_UNRESOLVED_TARGET
        entry = self.sources[path]
        if entry is None:
            self.requested.discard(path)
            return replace(occurrence, status="missing"), (
                None if occurrence.optional else Code.E21_FILE_MISSING
            )
        if len(item.ancestors) >= self.limits.max_depth:
            return failed, Code.E23_CONFIG_USING_DEPTH_LIMIT_EXCEEDED
        limit = self.limits.max_placements
        if limit is not None and len(self.documents) >= limit:
            return failed, Code.E23_CONFIG_PLACEMENT_LIMIT_EXCEEDED
        previous = self.accepted.get(path)
        if previous is not None:
            syntax = reparse_config(previous)
        else:
            if self.characters + len(entry.text) > self.limits.max_characters:
                return failed, Code.E23_CONFIG_CHARACTER_LIMIT_EXCEEDED
            syntax = parse_config_tolerant(
                entry.text,
                source_name=entry.source_name or str(path),
                source_path=path,
                revision=entry.revision,
            )
            count = count_declarations(syntax)
            if self.declarations + count > self.limits.max_declarations:
                return failed, Code.E23_CONFIG_DECLARATION_LIMIT_EXCEEDED
            self.declarations += count
            self.characters += len(entry.text)
            self.accepted[path] = syntax
        child = AnalysisDocument(
            len(self.documents),
            syntax,
            item.parent.document_id,
            detach_diagnostic_span(item.declaration.span),
            occurrence.alias,
        )
        self.documents.append(child)
        return replace(occurrence, status="resolved", document_id=child.document_id), None

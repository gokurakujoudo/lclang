"""Keep directive identities and outcomes independent of the file system.

Defines ``ImportSite``, ``ImportResolution``, ``is_site_key`` and ``collect_imports``.
"""

from dataclasses import KW_ONLY, dataclass
from typing import Literal

from lclang.config.config_document import ConfigDocument, ConfigImport, ConfigUsing
from lclang.error import AnalysisDiagnostic, ConfigurationErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor
from lclang.lang.engine.lexer.source_tokens import SourceTokens


def is_site_key(key: tuple[str, str, int]) -> bool:
    """Check the components of one immutable introduction key.

    :param key: Source name or path, revision and code-point offset.
    :returns: Whether the identity is complete and the offset is nonnegative.
    """
    return (
        type(key) is tuple
        and len(key) == 3
        and type(key[0]) is str
        and bool(key[0])
        and type(key[1]) is str
        and type(key[2]) is int
        and key[2] >= 0
    )


@guard_constructor(LclValidationError, ConfigurationErrorCode.E42_STALE_IMPORT_MAPPING)
@dataclass(frozen=True, slots=True)
class ImportSite:
    """Locate a directive in one specific expansion of a document.

    :param source_path: Physical path or logical name for an in-memory source.
    :param revision: Host revision for the document containing the directive.
    :param offset: Zero-based code-point offset of the first keyword character.
    :param chain: Parent sites in order from the root to the immediate parent.
    :raises LclValidationError: If any site has an invalid identity or offset.
    """

    source_path: str
    revision: str
    offset: int
    _: KW_ONLY
    chain: tuple[tuple[str, str, int], ...] = ()

    def __post_init__(self) -> None:
        """Reject malformed locations before a host can map them to a target.

        :raises LclValidationError: If any component cannot identify a site.
        """
        if (
            not is_site_key((self.source_path, self.revision, self.offset))
            or type(self.chain) is not tuple
            or not all(is_site_key(key) for key in self.chain)
        ):
            raise LclValidationError(
                "Invalid configuration import site.",
                code=ConfigurationErrorCode.E42_STALE_IMPORT_MAPPING,
            )


@dataclass(frozen=True, slots=True)
class ImportResolution:
    """Record what the analyzer knows about a file introduction.

    :param site: Versioned location of the directive.
    :param kind: Whether the source merges definitions or introduces a namespace.
    :param optional: Whether a confirmed missing direct target may be skipped.
    :param alias: Namespace reserved by an import, absent for using.
    :param status: Resolution outcome independent of runtime file availability.
    :param target_path: Resolved source identity, when available.
    :param document_id: Instance assigned to a successfully introduced document.
    """

    site: ImportSite
    kind: Literal["using", "import"]
    optional: bool
    alias: str | None
    status: Literal["resolved", "missing", "unresolved", "cycle", "invalid"]
    target_path: str | None
    document_id: int | None


def collect_imports(
    document: ConfigDocument,
    source: SourceTokens,
    document_id: int = 0,
    chain: tuple[tuple[str, str, int], ...] = (),
) -> tuple[tuple[ImportResolution, ...], tuple[AnalysisDiagnostic, ...]]:
    """Index directives without evaluating targets or assuming a file is missing.

    :param document: Unexpanded configuration declarations.
    :param source: Original characters and revision for this document.
    :param document_id: Instance that contains the directives.
    :param chain: Upstream source locations for this instance.
    :returns: One outcome and informational diagnostic per unresolved site.
    """
    imports: list[ImportResolution] = []
    diagnostics: list[AnalysisDiagnostic] = []
    path = str(document.origin.path or document.origin.name)
    for declaration in document.declarations:
        if not isinstance(declaration, (ConfigImport, ConfigUsing)):
            continue
        span = declaration.span
        start = span.start.offset
        line = source.source.text[start : span.end.offset]
        offset = start + len(line) - len(line.lstrip(" \t\f"))
        site = ImportSite(path, source.revision, offset, chain=chain)
        alias = declaration.alias if isinstance(declaration, ConfigImport) else None
        imports.append(
            ImportResolution(
                site,
                "using" if alias is None else "import",
                declaration.optional,
                alias,
                "unresolved",
                None,
                None,
            )
        )
        diagnostics.append(
            AnalysisDiagnostic(
                ConfigurationErrorCode.E42_UNRESOLVED_TARGET,
                "information",
                "The source for this directive is unresolved.",
                span,
                document_id=document_id,
            )
        )
    return tuple(imports), tuple(diagnostics)

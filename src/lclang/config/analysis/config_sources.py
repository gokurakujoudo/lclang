"""Host-provided source text for offline configuration analysis.

Defines ``ConfigSources``, ``SourceDocument``, ``normalize_path``, ``snapshot_sources`` and
``snapshot_targets``.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from lclang.config.analysis.dynamic_targets import DynamicTargets
from lclang.config.analysis.import_resolution import ImportSite
from lclang.error import ConfigurationErrorCode, LclValidationError
from lclang.error.operation_guard import guard_constructor, guard_failure


@dataclass(frozen=True, slots=True)
class SourceDocument:
    """Keep one version of a document, including unsaved edits.

    :param text: Complete original source, possibly empty.
    :param source_name: Optional diagnostic display label.
    :param revision: Host revision used to distinguish edits.
    """

    text: str = field(repr=False)
    source_name: str | None
    revision: str


def normalize_path(path: str | Path) -> Path:
    """Build a lexical path key without following symbolic links.

    :param path: Logical file identity in the host's namespace.
    :returns: Normalized absolute path on the current platform.
    :raises LclValidationError: If the path or its extension is invalid.
    """
    if type(path) is not str and not isinstance(path, Path):
        raise LclValidationError(
            "a source path must be text or a Path",
            code=ConfigurationErrorCode.E22_CONFIG_PATH_MUST_BE_TEXT_OR_PATH,
        )
    normalized = Path(os.path.abspath(path))
    if normalized.suffix != ".lclcfg":
        raise LclValidationError(
            "a source path must end in .lclcfg",
            code=ConfigurationErrorCode.E11_CONFIG_SOURCE_PATH_MUST_END_IN_LCLCFG,
        )
    return normalized


@guard_constructor(
    LclValidationError, ConfigurationErrorCode.E22_CONFIG_SOURCE_RESOLUTION_NATIVE_FAILURE
)
class ConfigSources:
    """Collect text and explicit absences for synchronous static analysis.

    Register each source with one writer before analysis begins. The analyzer
    copies this catalog at entry and never opens the paths it contains.
    """

    def __init__(self) -> None:
        """Create an empty catalog where every target is initially unresolved."""
        self._documents: dict[Path, SourceDocument | None] = {}
        self._targets: dict[ImportSite, Path | None] = {}

    @guard_failure(
        LclValidationError, ConfigurationErrorCode.E22_CONFIG_SOURCE_RESOLUTION_NATIVE_FAILURE
    )
    def define_source(
        self,
        path: str | Path,
        text: str,
        *,
        source_name: str | None = None,
        revision: str = "",
    ) -> None:
        """Register the complete text of a file without reading it from disk.

        :param path: Logical file identity, normalized lexically.
        :param text: Unicode text. An empty string denotes an existing document.
        :param source_name: Optional display name used for diagnostics.
        :param revision: Host revision of this text.
        :raises LclValidationError: If a field is invalid or this path already has different data.
        """
        key = normalize_path(path)
        if (
            type(text) is not str
            or type(revision) is not str
            or (source_name is not None and type(source_name) is not str)
        ):
            raise LclValidationError(
                "source text, name and revision must be strings",
                code=ConfigurationErrorCode.E11_CONFIG_TEXT_MUST_BE_A_STRING,
            )
        if source_name is not None and not source_name.strip():
            raise LclValidationError(
                "source name cannot be empty",
                code=ConfigurationErrorCode.E11_CONFIG_SOURCE_NAME_CANNOT_BE_EMPTY,
            )
        record = SourceDocument(text, source_name, revision)
        if self._documents.setdefault(key, record) != record:
            raise LclValidationError(
                "conflicting document registrations",
                code=ConfigurationErrorCode.E42_DUPLICATE_DOCUMENT,
            )

    @guard_failure(
        LclValidationError, ConfigurationErrorCode.E22_CONFIG_SOURCE_RESOLUTION_NATIVE_FAILURE
    )
    def mark_missing(self, path: str | Path) -> None:
        """Record that the host has confirmed the absence of a file.

        :param path: Logical target identity.
        :raises LclValidationError: If the path is invalid or already has text.
        """
        key = normalize_path(path)
        if self._documents.setdefault(key, None) is not None:
            raise LclValidationError(
                "cannot mark a registered document as missing",
                code=ConfigurationErrorCode.E42_DUPLICATE_DOCUMENT,
            )

    @guard_failure(LclValidationError, ConfigurationErrorCode.E42_STALE_IMPORT_MAPPING)
    def map_target(self, site: ImportSite, target: str | Path | None) -> None:
        """Set or update one dynamic directive's target for this exact expansion.

        :param site: Directive identity returned by a previous analysis.
        :param target: Catalog path, or None to confirm the direct target is absent.
        :raises LclValidationError: If the site or target path is invalid.
        """
        if type(site) is not ImportSite:
            raise LclValidationError(
                "expected an import site from the current source revision",
                code=ConfigurationErrorCode.E42_STALE_IMPORT_MAPPING,
            )
        self._targets[site] = None if target is None else normalize_path(target)


def snapshot_targets(sources: ConfigSources | None) -> DynamicTargets:
    """Copy dynamic selections independently of the source documents.

    :param sources: Source catalog already validated by ``snapshot_sources``.
    :returns: Target lookup isolated from subsequent host edits.
    """
    # Copy the same writer-owned catalog that supplies the source documents.
    targets = {} if sources is None else sources._targets  # pyright: ignore[reportPrivateUsage]
    return DynamicTargets(targets)


def snapshot_sources(sources: ConfigSources | None) -> dict[Path, SourceDocument | None]:
    """Detach the current inputs before walking any declarations.

    :param sources: Host catalog or None for an empty catalog.
    :returns: Independent path table. Missing entries have no key until confirmed.
    :raises LclValidationError: If the input is not a source catalog.
    """
    if sources is None:
        return {}
    if type(sources) is not ConfigSources:
        raise LclValidationError(
            "expected a ConfigSources catalog", code=ConfigurationErrorCode.E23_RESOLVER_RESULT_TYPE
        )
    # Only this module snapshots the mutable catalog for the import walker.
    return sources._documents.copy()  # pyright: ignore[reportPrivateUsage]

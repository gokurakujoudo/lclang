"""Match host-supplied targets to individual occurrences of dynamic directives.

Defines ``DynamicTargets`` and ``get_site_location``.
"""

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from lclang.config.analysis.import_resolution import ImportResolution, ImportSite
from lclang.error import ConfigurationErrorCode


def get_site_location(site: ImportSite) -> tuple[tuple[str, int], ...]:
    """Identify one expansion location across revisions without matching a target.

    :param site: Revision-specific identity of the directive and its ancestors.
    :returns: Ordered source names and code-point offsets, ending at the directive.
    """
    ancestors = tuple((path, offset) for path, _, offset in site.chain)
    return (*ancestors, (site.source_path, site.offset))


class DynamicTargets:
    """Keep exact target selections and recognize old revisions of the same location."""

    def __init__(self, mappings: Mapping[ImportSite, Path | None]) -> None:
        """Detach the host's current selections for a single analysis.

        :param mappings: Normalized target paths or confirmed absences keyed by exact site.
        """
        self._targets = dict(mappings)
        self._locations = frozenset(get_site_location(site) for site in self._targets)

    def resolve(
        self, occurrence: ImportResolution
    ) -> tuple[ImportResolution, ConfigurationErrorCode | None]:
        """Look up a dynamic target without evaluating any part of its expression.

        A different revision at the same location explains why the target is
        unknown. Only an exact match can supply a path or confirm absence.

        :param occurrence: Initial unresolved directive in this expansion.
        :returns: An outcome for the import walker and an optional diagnostic code.
        """
        site = occurrence.site
        if site not in self._targets:
            if get_site_location(site) in self._locations:
                return occurrence, ConfigurationErrorCode.E42_STALE_IMPORT_MAPPING
            return occurrence, ConfigurationErrorCode.E42_UNRESOLVED_TARGET
        target = self._targets[site]
        if target is None:
            code = None if occurrence.optional else ConfigurationErrorCode.E21_FILE_MISSING
            return replace(occurrence, status="missing"), code
        return replace(occurrence, target_path=str(target)), None

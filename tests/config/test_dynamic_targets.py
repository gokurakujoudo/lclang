"""Check how a dynamic introduction selects a host mapping for one expansion."""

from dataclasses import replace
from pathlib import Path

import pytest

from lclang.config.analysis.dynamic_targets import DynamicTargets
from lclang.config.analysis.import_resolution import ImportResolution, ImportSite
from lclang.error import ConfigurationErrorCode as Code


def make_import(site: ImportSite) -> ImportResolution:
    """Start with the unresolved state used by a named optional import."""
    return ImportResolution(site, "import", True, "rules", "unresolved", None, None)


def test_each_expansion_selects_its_own_target_from_one_snapshot() -> None:
    """Two imports of the same template can use different markets."""
    first = ImportSite("template.lclcfg", "1", 7, chain=(("root.lclcfg", "2", 10),))
    second = replace(first, chain=(("root.lclcfg", "2", 60),))
    uk = Path("rules/UK.lclcfg").absolute()
    jp = Path("rules/JP.lclcfg").absolute()
    mappings = {first: uk, second: jp}
    targets = DynamicTargets(mappings)
    mappings.clear()
    for site, path in ((first, uk), (second, jp)):
        original = make_import(site)
        selected, code = targets.resolve(original)
        assert code is None and selected == replace(original, target_path=str(path))
        assert original.target_path is None


def test_only_matching_revisions_can_confirm_absence() -> None:
    """A missing required target fails, while a missing optional target can be skipped."""
    site = ImportSite("draft", "new", 0)
    targets = DynamicTargets({site: None, replace(site, revision="old"): Path("old.lclcfg")})
    optional = make_import(site)
    required = replace(optional, optional=False)
    assert targets.resolve(optional) == (replace(optional, status="missing"), None)
    assert targets.resolve(required) == (
        replace(required, status="missing"),
        Code.E21_FILE_MISSING,
    )


@pytest.mark.parametrize(
    ("site", "reason"),
    [
        (ImportSite("leaf", "3", 1, chain=(("root", "1", 2),)), Code.E42_STALE_IMPORT_MAPPING),
        (ImportSite("leaf", "2", 1, chain=(("root", "3", 2),)), Code.E42_STALE_IMPORT_MAPPING),
        (ImportSite("leaf", "2", 7, chain=(("root", "1", 2),)), Code.E42_UNRESOLVED_TARGET),
        (ImportSite("leaf", "2", 1, chain=(("root", "1", 7),)), Code.E42_UNRESOLVED_TARGET),
        (ImportSite("leaf", "2", 1, chain=(("other", "1", 2),)), Code.E42_UNRESOLVED_TARGET),
        (ImportSite("other", "2", 1, chain=(("root", "1", 2),)), Code.E42_UNRESOLVED_TARGET),
        (ImportSite("leaf", "2", 1), Code.E42_UNRESOLVED_TARGET),
    ],
)
def test_stale_matches_are_distinct_from_other_sites(site: ImportSite, reason: Code) -> None:
    """No previous path or optional absence can leak into a new site."""
    earlier = ImportSite("leaf", "2", 1, chain=(("root", "1", 2),))
    occurrence = make_import(site)
    for target in (None, Path("secret.lclcfg")):
        selected, code = DynamicTargets({earlier: target}).resolve(occurrence)
        assert code == reason and selected == occurrence
        assert selected.status == "unresolved" and selected.target_path is None

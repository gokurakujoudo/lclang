"""Public `.lclcfg` parsing, analysis, loading, provenance, and runtime bridge.

Exports ``Config``, ``ConfigDefinition``, ``ConfigDeclaration``, ``ConfigDocument``,
``ConfigLoadLimits``, ``ConfigLoader``, ``ConfigSourceResolver``, ``ConfigUsing``,
``ConfigImport``, ``FileConfigResolver``, ``ResolvedConfigSource``, ``evaluate_config``,
``load_config``, ``parse_config``, ``parse_config_tolerant``, ``analyze_config``,
``ConfigAnalysisResult``, ``ConfigField``, ``ConfigSchema``, ``ConfigSources``, ``ImportSite`` and
``ImportResolution``.
"""

from lclang.config.analysis.config_analysis import analyze_config
from lclang.config.analysis.config_analysis_result import ConfigAnalysisResult
from lclang.config.analysis.config_schema import ConfigField, ConfigSchema
from lclang.config.analysis.config_sources import ConfigSources
from lclang.config.analysis.import_resolution import ImportResolution, ImportSite
from lclang.config.config_document import (
    ConfigDeclaration,
    ConfigDefinition,
    ConfigDocument,
    ConfigImport,
    ConfigUsing,
)
from lclang.config.config_loader import ConfigLoader
from lclang.config.config_loading import evaluate_config, load_config
from lclang.config.config_source import ResolvedConfigSource
from lclang.config.document_parser import parse_config
from lclang.config.file_resolver import FileConfigResolver
from lclang.config.loaded_config import Config
from lclang.config.loading_limit import ConfigLoadLimits
from lclang.config.source_resolver import ConfigSourceResolver
from lclang.config.tolerant_parser import parse_config_tolerant

# Unitless public export names come from this module's supported API; the explicit list keeps
# implementation helpers out of wildcard imports.
__all__ = [
    "Config",
    "ConfigAnalysisResult",
    "ConfigDefinition",
    "ConfigDeclaration",
    "ConfigDocument",
    "ConfigField",
    "ConfigLoadLimits",
    "ConfigLoader",
    "ConfigSchema",
    "ConfigSources",
    "ConfigSourceResolver",
    "ConfigUsing",
    "ConfigImport",
    "FileConfigResolver",
    "ImportResolution",
    "ImportSite",
    "ResolvedConfigSource",
    "analyze_config",
    "evaluate_config",
    "load_config",
    "parse_config",
    "parse_config_tolerant",
]

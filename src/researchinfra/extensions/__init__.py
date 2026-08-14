"""Public ResearchInfra extension SDK.

The extension API is versioned independently from the ResearchInfra package.
Only installed Python distributions discovered through ``researchinfra.plugins``
entry points are loaded. Workspace-local Python is never imported.
"""

from researchinfra.extensions.api import (
    ENTRY_POINT_GROUP,
    EXTENSION_API_VERSION,
    AgentBackendExtension,
    CheckerExtension,
    EmbeddingExtension,
    ExperimentBackendExtension,
    ExtensionDiagnostic,
    ExtensionKind,
    ExtensionManifest,
    ImporterExtension,
    ModelProviderExtension,
    PluginBundle,
    SkillExtension,
    VenueExtension,
)
from researchinfra.extensions.manager import ExtensionManager, ExtensionManagerError

__all__ = [
    "ENTRY_POINT_GROUP",
    "EXTENSION_API_VERSION",
    "AgentBackendExtension",
    "CheckerExtension",
    "EmbeddingExtension",
    "ExperimentBackendExtension",
    "ExtensionDiagnostic",
    "ExtensionKind",
    "ExtensionManager",
    "ExtensionManagerError",
    "ExtensionManifest",
    "ImporterExtension",
    "ModelProviderExtension",
    "PluginBundle",
    "SkillExtension",
    "VenueExtension",
]

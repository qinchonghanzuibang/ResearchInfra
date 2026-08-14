"""Stable public contracts for installed ResearchInfra plugins."""

from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

EXTENSION_API_VERSION = "1.0"
ENTRY_POINT_GROUP = "researchinfra.plugins"

ExtensionKind = Literal[
    "importer",
    "model",
    "embedding",
    "agent",
    "experiment",
    "venue",
    "checker",
    "skill",
]


class ExtensionModel(BaseModel):
    """Base model for the cross-package API boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExtensionManifest(ExtensionModel):
    """Non-secret identity, compatibility, and configuration metadata."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=64)
    api_version: str = EXTENSION_API_VERSION
    extension_types: tuple[ExtensionKind, ...] = Field(min_length=1)
    capabilities: tuple[str, ...] = ()
    config_schema: dict[str, Any] = Field(default_factory=dict)
    researchinfra_version: str = ">=0.2,<0.3"
    homepage: HttpUrl | None = None
    documentation: HttpUrl | None = None
    source: HttpUrl | None = None
    description: str = ""


class ExtensionDiagnostic(ExtensionModel):
    """A bounded, secret-free extension readiness result."""

    status: Literal["ready", "warning", "failed"]
    message: str = Field(min_length=1, max_length=1000)
    details: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class PluginBundle(ExtensionModel):
    """One entry-point payload containing a manifest and typed implementations."""

    manifest: ExtensionManifest
    extensions: dict[ExtensionKind, Any]

    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)


@runtime_checkable
class ImporterExtension(Protocol):
    """Preview-only importer contract; canonical commit remains a core service concern."""

    def preview(self, value: str, config: dict[str, Any]) -> list[dict[str, Any]]: ...


@runtime_checkable
class ModelProviderExtension(Protocol):
    """Text/structured provider contract."""

    def complete(self, prompt: str, config: dict[str, Any]) -> dict[str, Any]: ...


@runtime_checkable
class EmbeddingExtension(Protocol):
    """Embedding provider contract."""

    def embed(self, texts: list[str], config: dict[str, Any]) -> list[list[float]]: ...


@runtime_checkable
class AgentBackendExtension(Protocol):
    """Agent readiness contract; execution is still controlled by core approval gates."""

    def readiness(self, config: dict[str, Any]) -> ExtensionDiagnostic: ...


@runtime_checkable
class ExperimentBackendExtension(Protocol):
    """Experiment proposal contract; adapters cannot directly launch canonical runs."""

    def preview_run(self, request: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]: ...


@runtime_checkable
class VenueExtension(Protocol):
    """Venue profile contract."""

    def profile(self, config: dict[str, Any]) -> dict[str, Any]: ...


@runtime_checkable
class CheckerExtension(Protocol):
    """Read-only checker contract."""

    def check(self, record: dict[str, Any], config: dict[str, Any]) -> ExtensionDiagnostic: ...


@runtime_checkable
class SkillExtension(Protocol):
    """Prompt rendering contract."""

    def render(self, inputs: dict[str, Any], config: dict[str, Any]) -> str: ...

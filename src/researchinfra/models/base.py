"""Model provider protocol for agent-agnostic inference routing."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from researchinfra.schemas import ModelProviderConfig


@dataclass(frozen=True)
class ModelProviderResult:
    """Provider response envelope with normalized usage metadata."""

    text: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, int | float] = field(default_factory=dict)


class ModelProviderConfigurationError(RuntimeError):
    """Raised when a provider is not configured for inference."""


class ModelProviderRequestError(RuntimeError):
    """Raised when a provider request fails."""


class ModelProvider(ABC):
    """Base class for model providers.

    Provider adapters should keep credentials outside workspace files and read
    secret material from the environment or the caller's process context.
    """

    def __init__(self, config: ModelProviderConfig) -> None:
        self.config = config

    @property
    def provider_id(self) -> str:
        return self.config.id

    @property
    def capabilities(self) -> frozenset[str]:
        """Return only capabilities actually implemented by the adapter."""

        return frozenset({"chat"})

    @abstractmethod
    def complete(self, prompt: str, **kwargs: Any) -> ModelProviderResult:
        """Return a completion for a prompt."""

    def structured(self, prompt: str, **kwargs: Any) -> dict[str, Any]:
        """Return validated JSON when the adapter advertises structured output."""

        raise ModelProviderConfigurationError(
            f"Provider `{self.provider_id}` does not implement structured output."
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return embeddings when the adapter advertises them."""

        raise ModelProviderConfigurationError(
            f"Provider `{self.provider_id}` does not implement embeddings."
        )

    def stream(self, prompt: str, **kwargs: Any) -> Any:
        """Yield text deltas when the adapter advertises streaming."""

        raise ModelProviderConfigurationError(
            f"Provider `{self.provider_id}` does not implement streaming."
        )

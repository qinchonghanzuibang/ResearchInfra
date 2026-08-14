"""Workspace-local model provider registry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from researchinfra.models.adapters import provider_class, redact_sensitive_text
from researchinfra.schemas import ModelProviderConfig, ProviderKind, WorkspaceConfig
from researchinfra.workspace import WorkspaceError, load_workspace_config
from researchinfra.workspace_files import write_yaml


class ModelRegistryError(RuntimeError):
    """Raised when model registry configuration is invalid."""


MODEL_TASKS = ("reading", "writing", "reasoning", "cheap", "embedding")
PROVIDER_KINDS: tuple[ProviderKind, ...] = (
    "openai-compatible",
    "litellm",
    "ollama",
    "anthropic",
    "openrouter",
    "vllm",
)


class ModelRegistry:
    """Read and update model provider configuration without storing secrets."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.config_path = self.workspace / ".researchinfra" / "workspace.yaml"

    def list(self) -> dict[str, Any]:
        """Return sanitized provider registry state."""

        config = self._load()
        return {
            "defaults": dict(config.model_defaults),
            "providers": [self._provider_row(provider) for provider in config.model_providers],
        }

    def set_default(self, *, task: str, provider_id: str, model: str) -> WorkspaceConfig:
        """Set a task-specific default model provider."""

        if task not in MODEL_TASKS:
            raise ModelRegistryError(f"Unsupported model task: {task}")
        config = self._load()
        providers = list(config.model_providers)
        index = self._find_provider_index(providers, provider_id)
        if index is None:
            if provider_id not in PROVIDER_KINDS:
                raise ModelRegistryError(
                    f"Unknown provider `{provider_id}`. Expected one of: "
                    f"{', '.join(PROVIDER_KINDS)}"
                )
            providers.append(
                ModelProviderConfig(
                    id=provider_id,
                    provider=provider_id,  # type: ignore[arg-type]
                    model=model,
                    enabled=True,
                )
            )
        else:
            current = providers[index]
            providers[index] = current.model_copy(update={"model": model, "enabled": True})

        defaults = dict(config.model_defaults)
        defaults[task] = provider_id
        updated = config.model_copy(
            update={"model_providers": providers, "model_defaults": defaults}
        )
        self._write(updated)
        return updated

    def test(self, *, task: str | None = None) -> dict[str, Any]:
        """Return a local readiness check for the provider a runtime call would use."""

        if task is not None and task not in MODEL_TASKS:
            raise ModelRegistryError(f"Unsupported model task: {task}")
        config = self._load()
        provider = self._select_execution_provider(config, task=task)
        if provider is None:
            task_label = task or "default"
            return {
                "task": task_label,
                "provider_id": "(none)",
                "provider": "(none)",
                "model": "(not set)",
                "configured": False,
                "can_execute": False,
                "message": "No enabled model default is configured. Use "
                "`researchinfra model set-default` before running model-invoking commands.",
            }
        status = self._status_for(provider)
        return {
            "task": task or "default",
            "provider_id": provider.id,
            "provider": provider.provider,
            "model": provider.model or "(not set)",
            **status,
        }

    def provider_for_execution(self, *, task: str) -> ModelProviderConfig | None:
        """Return an explicitly configured provider for a runtime task, if one exists."""

        if task not in MODEL_TASKS:
            raise ModelRegistryError(f"Unsupported model task: {task}")
        return self._select_execution_provider(self._load(), task=task)

    def _load(self) -> WorkspaceConfig:
        try:
            return load_workspace_config(self.workspace)
        except WorkspaceError as exc:
            raise ModelRegistryError(str(exc)) from exc

    def _write(self, config: WorkspaceConfig) -> None:
        write_yaml(self.config_path, config.model_dump(mode="json"))

    def _select_execution_provider(
        self, config: WorkspaceConfig, *, task: str | None
    ) -> ModelProviderConfig | None:
        provider_id = config.model_defaults.get(task) if task else None
        if provider_id:
            index = self._find_provider_index(config.model_providers, provider_id)
            if index is not None:
                return config.model_providers[index]
            raise ModelRegistryError(f"Default provider not found for task `{task}`: {provider_id}")

        enabled = [provider for provider in config.model_providers if provider.enabled]
        if enabled:
            return enabled[0]
        return None

    def _find_provider_index(
        self, providers: list[ModelProviderConfig], provider_id: str
    ) -> int | None:
        for index, provider in enumerate(providers):
            if provider.id == provider_id or provider.provider == provider_id:
                return index
        return None

    def _provider_row(self, provider: ModelProviderConfig) -> dict[str, Any]:
        adapter = provider_class(provider.provider)(provider)
        status = self._status_for(provider)
        return {
            "id": provider.id,
            "provider": provider.provider,
            "enabled": provider.enabled,
            "model": provider.model or "",
            "base_url": redact_sensitive_text(provider.base_url or ""),
            "environment": sorted(provider.environment),
            "parameters": sorted(provider.parameters),
            "capabilities": sorted(adapter.capabilities),
            "configured": status["configured"],
            "readiness_message": status["message"],
        }

    def _status_for(self, provider: ModelProviderConfig) -> dict[str, Any]:
        adapter = provider_class(provider.provider)(provider)
        status_method = getattr(adapter, "status", None)
        if not callable(status_method):
            return {
                "configured": False,
                "can_execute": False,
                "capabilities": sorted(adapter.capabilities),
                "message": f"Provider `{provider.provider}` has no readiness hook.",
            }
        status = status_method()
        configured = bool(status.get("configured"))
        requirements = {
            "openai-compatible": "OPENAI_API_KEY and a model",
            "anthropic": "ANTHROPIC_API_KEY and a model",
            "openrouter": "OPENROUTER_API_KEY and a model",
            "ollama": "an Ollama model and reachable local server",
            "vllm": "a vLLM model and reachable local server",
            "litellm": "a LiteLLM model and reachable proxy",
        }
        return {
            **status,
            "configured": configured,
            "can_execute": configured,
            "message": f"{provider.provider} configuration is ready."
            if configured
            else (
                f"Complete {requirements.get(provider.provider, 'the required settings')} "
                f"for `{provider.provider}`. Credential values remain outside the workspace."
            ),
        }

"""Executable provider adapters with explicit, honest capability metadata."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from researchinfra.models.base import (
    ModelProvider,
    ModelProviderConfigurationError,
    ModelProviderRequestError,
    ModelProviderResult,
)

_SECRET_ENVIRONMENT_VARIABLES = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
    "LITELLM_API_KEY",
    "VLLM_API_KEY",
)
_SENSITIVE_VALUE_PATTERNS = (
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)([^\s,;\"'}]+)"),
    re.compile(r"(?i)(\bbearer\s+)([^\s,;\"'}]+)"),
    re.compile(
        r"(?i)([\"']?(?:api[_-]?key|token|access[_-]?token|secret|authorization)"
        r"[\"']?\s*[:=]\s*[\"']?)([^\s,}\]\"']+)"
    ),
)


class OpenAICompatibleProvider(ModelProvider):
    """OpenAI chat/embedding wire protocol, including compatible local servers."""

    api_key_environment = "OPENAI_API_KEY"
    base_url_environment = "OPENAI_BASE_URL"
    model_environment = "OPENAI_MODEL"
    default_base_url = "https://api.openai.com/v1"
    key_required = True
    provider_name = "openai-compatible"

    @property
    def capabilities(self) -> frozenset[str]:
        return frozenset({"chat", "structured", "embeddings", "streaming", "usage"})

    def _api_key(self) -> str | None:
        return os.environ.get(self.api_key_environment)

    def _base_url(self) -> str:
        return (
            os.environ.get(self.base_url_environment)
            or self.config.base_url
            or self.default_base_url
        ).rstrip("/")

    def _model(self) -> str:
        return os.environ.get(self.model_environment) or self.config.model or "gpt-4o-mini"

    def is_configured(self) -> bool:
        return bool(self._model() and (self._api_key() or not self.key_required))

    def status(self) -> dict[str, str | bool | list[str]]:
        return {
            "configured": self.is_configured(),
            "provider": self.provider_name,
            "base_url": redact_sensitive_text(self._base_url()),
            "model": self._model(),
            "api_key": "set"
            if self._api_key()
            else "not required"
            if not self.key_required
            else "missing",
            "capabilities": sorted(self.capabilities),
        }

    def complete(self, prompt: str, **kwargs: Any) -> ModelProviderResult:
        payload = self._chat_payload(prompt, stream=False, **kwargs)
        data = self._request("/chat/completions", payload)
        return ModelProviderResult(
            text=_extract_chat_text(data), raw=data, usage=_normalized_usage(data.get("usage"))
        )

    def structured(self, prompt: str, **kwargs: Any) -> dict[str, Any]:
        result = self.complete(
            prompt,
            response_format=kwargs.pop("response_format", {"type": "json_object"}),
            **kwargs,
        )
        try:
            value = json.loads(result.text or "")
        except json.JSONDecodeError as exc:
            raise ModelProviderRequestError("Provider returned malformed structured JSON.") from exc
        if not isinstance(value, dict):
            raise ModelProviderRequestError("Provider structured output must be a JSON object.")
        return value

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = str(self.config.parameters.get("embedding_model") or self._model())
        data = self._request("/embeddings", {"model": model, "input": texts})
        records = data.get("data")
        if not isinstance(records, list):
            raise ModelProviderRequestError("Embedding response is missing data.")
        vectors = []
        for record in sorted(records, key=lambda item: int(item.get("index", 0))):
            vector = record.get("embedding") if isinstance(record, dict) else None
            if not isinstance(vector, list) or not vector:
                raise ModelProviderRequestError("Embedding response contains a malformed vector.")
            vectors.append([float(value) for value in vector])
        if len(vectors) != len(texts):
            raise ModelProviderRequestError("Embedding response count does not match input count.")
        return vectors

    def stream(self, prompt: str, **kwargs: Any) -> Iterator[str]:
        payload = self._chat_payload(prompt, stream=True, **kwargs)
        with self._open("/chat/completions", payload) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                body = line.removeprefix("data:").strip()
                if body == "[DONE]":
                    break
                try:
                    data = json.loads(body)
                    delta = data["choices"][0]["delta"].get("content")
                except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
                    raise ModelProviderRequestError(
                        "Provider returned a malformed stream event."
                    ) from exc
                if isinstance(delta, str) and delta:
                    yield delta

    def _chat_payload(self, prompt: str, *, stream: bool, **kwargs: Any) -> dict[str, Any]:
        return {
            "model": self._model(),
            "messages": [{"role": "user", "content": prompt}],
            "temperature": kwargs.pop("temperature", 0.2),
            "stream": stream,
            **self.config.parameters,
            **kwargs,
        }

    def _headers(self) -> dict[str, str]:
        api_key = self._api_key()
        if self.key_required and not api_key:
            raise ModelProviderConfigurationError(
                f"{self.api_key_environment} is not set for provider `{self.provider_id}`."
            )
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def _open(self, path: str, payload: dict[str, Any]) -> Any:
        request = Request(
            f"{self._base_url()}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            return urlopen(request, timeout=60)  # noqa: S310
        except HTTPError as exc:
            raise ModelProviderRequestError(
                f"{self.provider_name} request failed with HTTP {exc.code}."
            ) from exc
        except URLError as exc:
            raise ModelProviderRequestError(
                f"{self.provider_name} request failed due to a network error."
            ) from exc

    def _request(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with self._open(path, payload) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ModelProviderRequestError("Provider returned an invalid JSON response.") from exc
        if not isinstance(data, dict):
            raise ModelProviderRequestError("Provider response must be a JSON object.")
        return data


class LiteLLMProvider(OpenAICompatibleProvider):
    """LiteLLM proxy adapter using its OpenAI-compatible contract."""

    api_key_environment = "LITELLM_API_KEY"
    base_url_environment = "LITELLM_BASE_URL"
    model_environment = "LITELLM_MODEL"
    default_base_url = "http://127.0.0.1:4000/v1"
    key_required = False
    provider_name = "litellm"


class OpenRouterProvider(OpenAICompatibleProvider):
    """OpenRouter adapter using its documented OpenAI-compatible contract."""

    api_key_environment = "OPENROUTER_API_KEY"
    base_url_environment = "OPENROUTER_BASE_URL"
    model_environment = "OPENROUTER_MODEL"
    default_base_url = "https://openrouter.ai/api/v1"
    provider_name = "openrouter"


class VLLMProvider(OpenAICompatibleProvider):
    """vLLM OpenAI-compatible server adapter."""

    api_key_environment = "VLLM_API_KEY"
    base_url_environment = "VLLM_BASE_URL"
    model_environment = "VLLM_MODEL"
    default_base_url = "http://127.0.0.1:8000/v1"
    key_required = False
    provider_name = "vllm"


class OllamaProvider(OpenAICompatibleProvider):
    """Native Ollama chat and embedding adapter."""

    base_url_environment = "OLLAMA_BASE_URL"
    model_environment = "OLLAMA_MODEL"
    default_base_url = "http://127.0.0.1:11434"
    key_required = False
    provider_name = "ollama"

    @property
    def capabilities(self) -> frozenset[str]:
        return frozenset({"chat", "structured", "embeddings", "streaming", "usage"})

    def complete(self, prompt: str, **kwargs: Any) -> ModelProviderResult:
        response_format = kwargs.pop("format", None)
        payload = {
            "model": self._model(),
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": {**self.config.parameters, **kwargs},
        }
        if response_format is not None:
            payload["format"] = response_format
        data = self._request(
            "/api/chat",
            payload,
        )
        message = data.get("message")
        text = message.get("content") if isinstance(message, dict) else None
        usage = {
            "prompt_tokens": int(data.get("prompt_eval_count", 0)),
            "completion_tokens": int(data.get("eval_count", 0)),
        }
        return ModelProviderResult(
            text=text if isinstance(text, str) else None, raw=data, usage=usage
        )

    def structured(self, prompt: str, **kwargs: Any) -> dict[str, Any]:
        result = self.complete(prompt, format="json", **kwargs)
        try:
            value = json.loads(result.text or "")
        except json.JSONDecodeError as exc:
            raise ModelProviderRequestError("Ollama returned malformed structured JSON.") from exc
        if not isinstance(value, dict):
            raise ModelProviderRequestError("Ollama structured output must be an object.")
        return value

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = str(self.config.parameters.get("embedding_model") or self._model())
        data = self._request("/api/embed", {"model": model, "input": texts})
        vectors = data.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise ModelProviderRequestError("Ollama returned malformed embeddings.")
        return [[float(value) for value in vector] for vector in vectors]

    def stream(self, prompt: str, **kwargs: Any) -> Iterator[str]:
        payload = {
            "model": self._model(),
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
            "options": {**self.config.parameters, **kwargs},
        }
        with self._open("/api/chat", payload) as response:
            for raw in response:
                try:
                    data = json.loads(raw.decode("utf-8"))
                    message = data.get("message", {})
                    delta = message.get("content") if isinstance(message, dict) else None
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise ModelProviderRequestError(
                        "Ollama returned a malformed stream event."
                    ) from exc
                if isinstance(delta, str) and delta:
                    yield delta


class AnthropicProvider(ModelProvider):
    """Anthropic Messages API adapter with JSON and streaming support."""

    @property
    def capabilities(self) -> frozenset[str]:
        return frozenset({"chat", "structured", "streaming", "usage"})

    def status(self) -> dict[str, str | bool | list[str]]:
        key = os.environ.get("ANTHROPIC_API_KEY")
        model = os.environ.get("ANTHROPIC_MODEL") or self.config.model
        return {
            "configured": bool(key and model),
            "provider": "anthropic",
            "base_url": redact_sensitive_text(
                os.environ.get("ANTHROPIC_BASE_URL")
                or self.config.base_url
                or "https://api.anthropic.com"
            ),
            "model": model or "(not set)",
            "api_key": "set" if key else "missing",
            "capabilities": sorted(self.capabilities),
        }

    def complete(self, prompt: str, **kwargs: Any) -> ModelProviderResult:
        data = self._request(prompt, stream=False, **kwargs)
        content = data.get("content", [])
        text = "".join(
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        )
        return ModelProviderResult(
            text=text or None, raw=data, usage=_normalized_usage(data.get("usage"))
        )

    def structured(self, prompt: str, **kwargs: Any) -> dict[str, Any]:
        result = self.complete(prompt + "\nReturn only one JSON object.", **kwargs)
        try:
            value = json.loads(result.text or "")
        except json.JSONDecodeError as exc:
            raise ModelProviderRequestError(
                "Anthropic returned malformed structured JSON."
            ) from exc
        if not isinstance(value, dict):
            raise ModelProviderRequestError("Anthropic structured output must be an object.")
        return value

    def stream(self, prompt: str, **kwargs: Any) -> Iterator[str]:
        with self._open(prompt, stream=True, **kwargs) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    data = json.loads(line.removeprefix("data:").strip())
                except json.JSONDecodeError as exc:
                    raise ModelProviderRequestError(
                        "Anthropic returned a malformed stream event."
                    ) from exc
                delta = data.get("delta", {})
                text = delta.get("text") if isinstance(delta, dict) else None
                if isinstance(text, str) and text:
                    yield text

    def _open(self, prompt: str, *, stream: bool, **kwargs: Any) -> Any:
        key = os.environ.get("ANTHROPIC_API_KEY")
        model = os.environ.get("ANTHROPIC_MODEL") or self.config.model
        if not key or not model:
            raise ModelProviderConfigurationError(
                "ANTHROPIC_API_KEY and an Anthropic model are required."
            )
        base_url = (
            os.environ.get("ANTHROPIC_BASE_URL")
            or self.config.base_url
            or "https://api.anthropic.com"
        ).rstrip("/")
        payload = {
            "model": model,
            "max_tokens": kwargs.pop("max_tokens", 1024),
            "messages": [{"role": "user", "content": prompt}],
            "stream": stream,
            **self.config.parameters,
            **kwargs,
        }
        request = Request(
            f"{base_url}/v1/messages",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            method="POST",
        )
        try:
            return urlopen(request, timeout=60)  # noqa: S310
        except HTTPError as exc:
            raise ModelProviderRequestError(
                f"Anthropic request failed with HTTP {exc.code}."
            ) from exc
        except URLError as exc:
            raise ModelProviderRequestError(
                "Anthropic request failed due to a network error."
            ) from exc

    def _request(self, prompt: str, *, stream: bool, **kwargs: Any) -> dict[str, Any]:
        try:
            with self._open(prompt, stream=stream, **kwargs) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ModelProviderRequestError("Anthropic returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise ModelProviderRequestError("Anthropic response must be an object.")
        return data


def provider_class(kind: str) -> type[ModelProvider]:
    """Return the concrete built-in adapter for one configured provider kind."""

    providers: dict[str, type[ModelProvider]] = {
        "openai-compatible": OpenAICompatibleProvider,
        "litellm": LiteLLMProvider,
        "ollama": OllamaProvider,
        "anthropic": AnthropicProvider,
        "openrouter": OpenRouterProvider,
        "vllm": VLLMProvider,
    }
    try:
        return providers[kind]
    except KeyError as exc:
        raise ModelProviderConfigurationError(f"Unsupported provider kind: {kind}") from exc


def _extract_chat_text(data: dict[str, Any]) -> str | None:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    if not isinstance(first, dict):
        return None
    message = first.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        return content if isinstance(content, str) else None
    text = first.get("text")
    return text if isinstance(text, str) else None


def _normalized_usage(value: Any) -> dict[str, int | float]:
    if not isinstance(value, dict):
        return {}
    aliases = {
        "input_tokens": "prompt_tokens",
        "output_tokens": "completion_tokens",
        "prompt_tokens": "prompt_tokens",
        "completion_tokens": "completion_tokens",
        "total_tokens": "total_tokens",
    }
    return {
        aliases[key]: number
        for key, number in value.items()
        if key in aliases and isinstance(number, (int, float)) and not isinstance(number, bool)
    }


def redact_sensitive_text(value: str) -> str:
    """Redact secrets before a provider value is exposed to a caller or CLI."""

    redacted = value
    for environment_name in _SECRET_ENVIRONMENT_VARIABLES:
        secret = os.environ.get(environment_name)
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    for pattern in _SENSITIVE_VALUE_PATTERNS:
        redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted

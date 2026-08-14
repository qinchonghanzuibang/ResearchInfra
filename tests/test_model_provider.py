import json
from io import BytesIO

import pytest

from researchinfra.models.adapters import (
    AnthropicProvider,
    LiteLLMProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    OpenRouterProvider,
    VLLMProvider,
    provider_class,
    redact_sensitive_text,
)
from researchinfra.models.base import ModelProviderConfigurationError
from researchinfra.schemas import ModelProviderConfig


def test_openai_compatible_provider_reports_missing_key(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    provider = OpenAICompatibleProvider(
        ModelProviderConfig(id="openai-compatible", provider="openai-compatible")
    )

    assert provider.status()["api_key"] == "missing"

    try:
        provider.complete("hello")
    except ModelProviderConfigurationError as exc:
        assert "OPENAI_API_KEY is not set" in str(exc)
    else:
        raise AssertionError("Expected missing API key to raise a clear configuration error")


class FakeResponse(BytesIO):
    def __enter__(self):  # type: ignore[no-untyped-def]
        return self

    def __exit__(self, *_args):  # type: ignore[no-untyped-def]
        self.close()
        return False


def test_openai_compatible_executes_chat_structured_embeddings_and_stream(
    monkeypatch,
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    requests = []
    responses = iter(
        [
            {"choices": [{"message": {"content": "hello"}}], "usage": {"total_tokens": 3}},
            {"choices": [{"message": {"content": '{"ok": true}'}}]},
            {"data": [{"index": 0, "embedding": [0.1, 0.2]}], "usage": {"total_tokens": 2}},
        ]
    )

    def fake_urlopen(request, timeout):  # type: ignore[no-untyped-def]
        requests.append((request, timeout))
        return FakeResponse(json.dumps(next(responses)).encode())

    monkeypatch.setattr("researchinfra.models.adapters.urlopen", fake_urlopen)
    provider = OpenAICompatibleProvider(
        ModelProviderConfig(
            id="openai-compatible",
            provider="openai-compatible",
            model="test-model",
            base_url="https://provider.example/v1",
        )
    )

    result = provider.complete("hello")
    assert result.text == "hello"
    assert result.usage["total_tokens"] == 3
    assert provider.structured("json") == {"ok": True}
    assert provider.embed(["text"]) == [[0.1, 0.2]]
    assert all(item[0].get_header("Authorization") == "Bearer private-key" for item in requests)

    def fake_stream(_request, timeout):  # type: ignore[no-untyped-def]
        assert timeout == 60
        return FakeResponse(
            b'data: {"choices":[{"delta":{"content":"A"}}]}\n'
            b'data: {"choices":[{"delta":{"content":"B"}}]}\n'
            b"data: [DONE]\n"
        )

    monkeypatch.setattr("researchinfra.models.adapters.urlopen", fake_stream)
    assert list(provider.stream("stream")) == ["A", "B"]


def test_anthropic_and_ollama_execute_their_native_protocols(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    captured = []

    def fake_urlopen(request, timeout):  # type: ignore[no-untyped-def]
        captured.append(json.loads(request.data))
        if request.full_url.endswith("/v1/messages"):
            return FakeResponse(
                json.dumps(
                    {
                        "content": [{"type": "text", "text": "anthropic"}],
                        "usage": {"input_tokens": 2, "output_tokens": 1},
                    }
                ).encode()
            )
        return FakeResponse(
            json.dumps(
                {
                    "message": {"content": '{"ollama": true}'},
                    "prompt_eval_count": 2,
                    "eval_count": 3,
                }
            ).encode()
        )

    monkeypatch.setattr("researchinfra.models.adapters.urlopen", fake_urlopen)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-secret")
    anthropic = AnthropicProvider(
        ModelProviderConfig(id="anthropic", provider="anthropic", model="claude-test")
    )
    assert anthropic.complete("hello").text == "anthropic"
    ollama = OllamaProvider(ModelProviderConfig(id="ollama", provider="ollama", model="llama-test"))
    assert ollama.structured("json") == {"ollama": True}
    assert captured[-1]["format"] == "json"
    assert "format" not in captured[-1]["options"]


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("openai-compatible", OpenAICompatibleProvider),
        ("anthropic", AnthropicProvider),
        ("openrouter", OpenRouterProvider),
        ("ollama", OllamaProvider),
        ("vllm", VLLMProvider),
        ("litellm", LiteLLMProvider),
    ],
)
def test_provider_capabilities_are_adapter_backed(kind, expected) -> None:  # type: ignore[no-untyped-def]
    provider = provider_class(kind)(ModelProviderConfig(id=kind, provider=kind))
    assert isinstance(provider, expected)
    assert "chat" in provider.capabilities
    assert ("embeddings" in provider.capabilities) is not isinstance(provider, AnthropicProvider)
    assert "streaming" in provider.capabilities
    assert "usage" in provider.capabilities


def test_secret_redaction_covers_headers_and_structured_values() -> None:
    rendered = redact_sensitive_text('Authorization: Bearer abc123 api_key="def456" token=ghi789')
    assert "abc123" not in rendered
    assert "def456" not in rendered
    assert "ghi789" not in rendered

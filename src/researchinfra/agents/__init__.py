"""Capability-based agent backend interfaces and adapters."""

from researchinfra.agents.adapters import (
    ApiAgentBackend,
    ClaudeCodeAgentBackend,
    CodexAgentBackend,
    DeterministicFakeAgentBackend,
    ManualAgentBackend,
    OpenClawAgentBackend,
    OpenHandsAgentBackend,
    ShellAgentBackend,
)
from researchinfra.agents.base import AgentBackend, AgentBackendResult, AgentExecutionRequest

__all__ = [
    "AgentBackend",
    "AgentBackendResult",
    "AgentExecutionRequest",
    "ApiAgentBackend",
    "ClaudeCodeAgentBackend",
    "CodexAgentBackend",
    "DeterministicFakeAgentBackend",
    "ManualAgentBackend",
    "OpenClawAgentBackend",
    "OpenHandsAgentBackend",
    "ShellAgentBackend",
]

"""Capability-based agent backend protocol."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Any

from researchinfra.schemas import (
    AgentBackendConfig,
    AgentBackendReadiness,
    AgentContextBundle,
    AgentTask,
)

EventCallback = Callable[[str, str, dict[str, Any] | None], None]


@dataclass(frozen=True)
class AgentExecutionRequest:
    """Bounded execution input prepared by the runtime service."""

    task: AgentTask
    context_bundle: AgentContextBundle
    prompt: str
    working_directory: Path
    timeout_seconds: int
    cancel_event: Event
    emit: EventCallback


@dataclass(frozen=True)
class AgentBackendResult:
    """Result returned by an agent backend adapter."""

    task_id: str
    status: str
    outputs: dict[str, Any] = field(default_factory=dict)
    message: str | None = None
    invocation: list[str] = field(default_factory=list)
    backend_version: str | None = None
    model: str | None = None
    token_usage: int | None = None
    cost_usd: float | None = None
    usage_available: bool = False
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None


class AgentBackend(ABC):
    """Base class for agent backends.

    Implementations may call local tools, external APIs, or manual workflows,
    but they should keep task records file-first and human approval explicit.
    """

    def __init__(self, config: AgentBackendConfig) -> None:
        self.config = config

    @property
    def backend_id(self) -> str:
        return self.config.id

    @abstractmethod
    def readiness(self) -> AgentBackendReadiness:
        """Return honest executable/configuration and capability state."""

    @abstractmethod
    def run(self, request: AgentExecutionRequest) -> AgentBackendResult:
        """Run or enqueue an agent task for a workspace."""

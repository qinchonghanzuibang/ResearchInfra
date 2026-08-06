"""Shared application services for CLI and web entry points."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from researchinfra.application.services import ResearchWorkbench

__all__ = ["ResearchWorkbench"]


def __getattr__(name: str) -> Any:
    """Keep the public facade import lazy so domain modules can share storage helpers."""

    if name == "ResearchWorkbench":
        from researchinfra.application.services import ResearchWorkbench

        return ResearchWorkbench
    raise AttributeError(name)

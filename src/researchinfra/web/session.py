"""Local-only workspace launcher and mutable Workbench session."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from researchinfra.application.preferences import ApplicationPreferences
from researchinfra.application.services import ResearchWorkbench
from researchinfra.workspace import (
    WorkspaceConfigError,
    WorkspaceError,
    init_workspace,
    load_workspace_config,
    require_workspace,
)

SUPPORTED_SCHEMA_VERSION = "0.1"


class NoWorkspaceSelectedError(WorkspaceError):
    """Raised when a normal API is used while the launcher is active."""


class LauncherDisabledError(WorkspaceError):
    """Raised when local path operations are attempted in remote-bound mode."""


class WorkbenchSession:
    """Mutable, process-local selection used by launcher-safe API routes."""

    def __init__(
        self,
        workspace: str | Path | None,
        *,
        launcher_enabled: bool,
        preferences: ApplicationPreferences | None = None,
    ) -> None:
        self.launcher_enabled = launcher_enabled
        self.preferences = preferences or ApplicationPreferences()
        self.current: ResearchWorkbench | None = None
        if workspace is not None:
            self.open(workspace, remember=launcher_enabled, allow_when_disabled=True)

    @property
    def workbench(self) -> ResearchWorkbench:
        if self.current is None:
            raise NoWorkspaceSelectedError("Select or create a workspace in the launcher first.")
        return self.current

    def status(self) -> dict[str, Any]:
        selected = None
        if self.current is not None:
            config = load_workspace_config(self.current.workspace)
            selected = {"name": config.name}
            if self.launcher_enabled:
                selected["path"] = str(self.current.workspace)
        return {
            "launcher_enabled": self.launcher_enabled,
            "switching_enabled": self.launcher_enabled,
            "selected": selected,
            "recent": self.preferences.recent_workspaces() if self.launcher_enabled else [],
        }

    def create(self, path: str, *, name: str | None = None) -> dict[str, Any]:
        self._require_launcher()
        try:
            result = init_workspace(path, name=name)
        except PermissionError as exc:
            raise WorkspaceError("Permission denied while creating the workspace.") from exc
        return self.open(result.path)

    def open(
        self,
        path: str | Path,
        *,
        remember: bool = True,
        allow_when_disabled: bool = False,
    ) -> dict[str, Any]:
        if not allow_when_disabled:
            self._require_launcher()
        try:
            workspace = require_workspace(path)
            config = load_workspace_config(workspace)
            _require_supported_schema(config.schema_version)
            if not os.access(workspace, os.R_OK | os.W_OK):
                raise WorkspaceError("The workspace is not readable and writable by this user.")
            workbench = ResearchWorkbench(workspace, user_config_dir=self.preferences.config_dir)
            workbench.index.ensure_fresh()
        except PermissionError as exc:
            raise WorkspaceError("Permission denied while opening the workspace.") from exc
        self.current = workbench
        if remember and self.launcher_enabled:
            self.preferences.remember_workspace(workspace, name=config.name)
        return {
            "name": config.name,
            "path": str(workspace),
            "schema_version": config.schema_version,
        }

    def switch(self) -> dict[str, Any]:
        self._require_launcher()
        self.current = None
        return self.status()

    def remove_recent(self, path: str) -> dict[str, Any]:
        self._require_launcher()
        self.preferences.remove_recent(path)
        return self.status()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.workbench, name)

    def _require_launcher(self) -> None:
        if not self.launcher_enabled:
            raise LauncherDisabledError(
                "Workspace launcher and switching are disabled for non-loopback binding."
            )


def _require_supported_schema(value: str) -> None:
    try:
        current = tuple(int(part) for part in value.split("."))
        supported = tuple(int(part) for part in SUPPORTED_SCHEMA_VERSION.split("."))
    except ValueError as exc:
        raise WorkspaceConfigError(f"Unsupported workspace schema version: {value}") from exc
    if current > supported:
        raise WorkspaceConfigError(
            f"Workspace schema {value} is newer than supported schema {SUPPORTED_SCHEMA_VERSION}."
        )

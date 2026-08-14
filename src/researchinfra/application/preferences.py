"""Operating-system local preferences for launcher and onboarding state."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from platformdirs import user_config_path

from researchinfra.workspace_files import atomic_write_text


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ApplicationPreferences:
    """Small non-scientific preference store outside research workspaces."""

    def __init__(self, config_dir: str | Path | None = None) -> None:
        self.config_dir = (
            Path(config_dir).expanduser().resolve()
            if config_dir is not None
            else user_config_path("researchinfra", ensure_exists=False)
        )
        self.path = self.config_dir / "preferences.json"

    def recent_workspaces(self) -> list[dict[str, str]]:
        records = self._read().get("recent_workspaces", [])
        if not isinstance(records, list):
            return []
        safe: list[dict[str, str]] = []
        for record in records:
            if not isinstance(record, dict):
                continue
            path = record.get("path")
            name = record.get("name")
            opened = record.get("last_opened_at")
            if all(isinstance(value, str) and value for value in (path, name, opened)):
                safe.append({"path": path, "name": name, "last_opened_at": opened})
        return sorted(safe, key=lambda item: item["last_opened_at"], reverse=True)[:12]

    def remember_workspace(self, workspace: str | Path, *, name: str) -> None:
        normalized = str(Path(workspace).expanduser().resolve())
        data = self._read()
        records = [
            record for record in self.recent_workspaces() if record.get("path") != normalized
        ]
        records.insert(
            0,
            {
                "path": normalized,
                "name": name.strip() or Path(normalized).name,
                "last_opened_at": _now(),
            },
        )
        data["recent_workspaces"] = records[:12]
        self._write(data)

    def remove_recent(self, workspace: str | Path) -> None:
        normalized = str(Path(workspace).expanduser().resolve())
        data = self._read()
        data["recent_workspaces"] = [
            record for record in self.recent_workspaces() if record.get("path") != normalized
        ]
        self._write(data)

    def onboarding_completed(self, workspace: str | Path) -> bool:
        key = str(Path(workspace).expanduser().resolve())
        values = self._read().get("onboarding", {})
        if not isinstance(values, dict):
            return False
        record = values.get(key, {})
        return bool(isinstance(record, dict) and record.get("completed"))

    def set_onboarding_completed(self, workspace: str | Path, completed: bool) -> None:
        key = str(Path(workspace).expanduser().resolve())
        data = self._read()
        values = data.get("onboarding")
        if not isinstance(values, dict):
            values = {}
        values[key] = {"completed": completed, "updated_at": _now()}
        data["onboarding"] = values
        self._write(data)

    def extension_preferences(self) -> dict[str, dict[str, Any]]:
        """Return OS-local plugin preferences without resolving secret values."""

        values = self._read().get("extensions", {})
        if not isinstance(values, dict):
            return {}
        return {
            str(key): dict(value)
            for key, value in values.items()
            if isinstance(key, str) and isinstance(value, dict)
        }

    def set_extension_enabled(self, plugin_id: str, enabled: bool) -> None:
        """Persist a per-user enable switch for installed trusted code."""

        data = self._read()
        extensions = data.get("extensions")
        if not isinstance(extensions, dict):
            extensions = {}
        record = extensions.get(plugin_id)
        if not isinstance(record, dict):
            record = {}
        extensions[plugin_id] = {**record, "enabled": enabled, "updated_at": _now()}
        data["extensions"] = extensions
        self._write(data)

    def set_extension_config(
        self,
        plugin_id: str,
        *,
        user: dict[str, Any],
        secret_environment: dict[str, str],
    ) -> None:
        """Persist non-secret user settings and secret environment variable names."""

        data = self._read()
        extensions = data.get("extensions")
        if not isinstance(extensions, dict):
            extensions = {}
        record = extensions.get(plugin_id)
        if not isinstance(record, dict):
            record = {}
        extensions[plugin_id] = {
            **record,
            "config": user,
            "secret_environment": secret_environment,
            "updated_at": _now(),
        }
        data["extensions"] = extensions
        self._write(data)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, Any]) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(data, indent=2, sort_keys=True) + "\n")
